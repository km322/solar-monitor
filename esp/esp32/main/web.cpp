#include "web.hpp"

#include <netinet/tcp.h>

#include <algorithm>
#include <atomic>
#include <cstdio>
#include <cstring>

#include "esp_app_desc.h"
#include "esp_log.h"
#include "esp_task_wdt.h"
#include "lwip/sockets.h"
#include "sdkconfig.h"
#include "timer.hpp"
#include "watch.hpp"
#if CONFIG_SM_PROBE
#include "probe.hpp"
#endif

namespace web {
namespace {

#include "dashboard_files.inc"

extern "C" const char kStaticBytes[] asm("_binary_dashboard_files_bin_start");

constexpr char kTag[] = "web";
constexpr char kSecurityHeaders[] =
    "X-Content-Type-Options: nosniff\r\n"
    "Referrer-Policy: same-origin\r\n"
    "X-Frame-Options: DENY\r\n"
    "Content-Security-Policy: default-src 'self'; style-src 'self' 'unsafe-inline'; base-uri 'none'; "
    "form-action 'self'; object-src 'none'; frame-ancestors 'none'\r\n";

constexpr int kBrowserSockets = 11;
static_assert(kBrowserSockets + 9 <= CONFIG_LWIP_MAX_SOCKETS);

constexpr int64_t kRequestUs = 15'000'000;
constexpr int64_t kAnswerUs = 15'000'000;
constexpr int64_t kUnusedConnectionUs = 10'000'000;
constexpr uint64_t kSweepEveryUs = 2'000'000;
constexpr uint32_t kHangSeconds = 60;

httpd_handle_t g_server = nullptr;
std::atomic<uint32_t> g_alive_s = 0;
std::atomic<uint32_t> g_asked_s = 0;
std::atomic<bool> g_sweep_queued = false;
struct Connection {
    int64_t opened_us;
    int64_t request_deadline_us;
} g_connections[CONFIG_LWIP_MAX_SOCKETS];
char g_cookies[CONFIG_HTTPD_MAX_REQ_HDR_LEN];

solar::Dashboard* g_dashboard = nullptr;
bool (*g_check)(httpd_req_t* request, solar::Dashboard::Next what) = nullptr;
solar::SetupSite* g_setup = nullptr;
void (*g_setup_done)() = nullptr;

uint32_t uptime_s() { return static_cast<uint32_t>(esp_timer_get_time() / 1'000'000); }

/// Reads `moment` first: another task may move it on meanwhile, and the difference must not fall below 0.
uint32_t seconds_since(const std::atomic<uint32_t>& moment) {
    const uint32_t then = moment;
    return uptime_s() - then;
}

Connection& connection(int socket) { return g_connections[socket - LWIP_SOCKET_OFFSET]; }

/// The time limit is for the whole answer, or for each piece of one that is written while the PVS task works.
class BrowserResponse final : public solar::Response {
   public:
    enum class Limit { kAnswer, kPiece };

    explicit BrowserResponse(httpd_req_t* request, Limit limit = Limit::kAnswer) : request_(request), limit_(limit) {}

    void start(int status, const char* type, const char* cache_control, std::string_view headers) override {
        chunked_ = true;
        send_head(status, type, cache_control, "Transfer-Encoding: chunked\r\n", headers);
    }

    bool write(std::string_view piece) override {
        if (request_->method == HTTP_HEAD) return false;
        if (limit_ == Limit::kPiece) {
            esp_task_wdt_reset();
            deadline_us_ = esp_timer_get_time() + kAnswerUs;
        }
        char size_line[12];
        const int length = std::snprintf(size_line, sizeof size_line, "%x\r\n", static_cast<unsigned>(piece.size()));
        send({size_line, static_cast<size_t>(length)});
        send(piece);
        send("\r\n");
        return !failed_;
    }

    bool send_file(std::string_view name) override {
        const auto* file = std::find_if(std::begin(kStaticFiles), std::end(kStaticFiles),
                                        [&](const StaticFile& f) { return f.name == name; });
        if (file == std::end(kStaticFiles)) return false;
        char headers[96];
        std::snprintf(headers, sizeof headers, "ETag: \"%s\"\r\n%s", file->etag,
                      file->gzip ? "Content-Encoding: gzip\r\n" : "");
        char known[64];
        const bool unchanged =
            httpd_req_get_hdr_value_str(request_, "If-None-Match", known, sizeof known) == ESP_OK &&
            std::strstr(known, file->etag);
        char length_line[40] = "";
        if (!unchanged) {
            std::snprintf(length_line, sizeof length_line, "Content-Length: %lu\r\n",
                          static_cast<unsigned long>(file->size));
        }
        send_head(unchanged ? 304 : 200, file->type, "no-cache", length_line, headers);
        if (!unchanged && request_->method != HTTP_HEAD) send({kStaticBytes + file->offset, file->size});
        return true;
    }

    void allow_more_time() override {
        g_alive_s = uptime_s();
        deadline_us_ = esp_timer_get_time() + kAnswerUs;
    }

    void finish() {
        if (chunked_ && request_->method != HTTP_HEAD) send("0\r\n\r\n");
    }

   private:
    void send_head(int status, const char* type, const char* cache_control, const char* length_line,
                   std::string_view headers) {
        char head[1024];
        const int length = std::snprintf(head, sizeof head,
                                         "HTTP/1.1 %d \r\nServer: SolarMonitor\r\nContent-Type: %s\r\n%s"
                                         "Cache-Control: %s\r\nConnection: close\r\n%.*s%s"
                                         "X-Dashboard-Version: %s\r\n\r\n",
                                         status, type, length_line, cache_control, static_cast<int>(headers.size()),
                                         headers.data(), kSecurityHeaders, kStaticVersion);
        send({head, static_cast<size_t>(length)});
    }

    void send(std::string_view bytes) {
        while (!bytes.empty() && !failed_) {
            const int sent = httpd_send(request_, bytes.data(), bytes.size());
            if (sent > 0) bytes.remove_prefix(sent);
            failed_ = (sent <= 0 && sent != HTTPD_SOCK_ERR_TIMEOUT) || esp_timer_get_time() >= deadline_us_;
        }
    }

    httpd_req_t* request_;
    Limit limit_;
    int64_t deadline_us_ = esp_timer_get_time() + kAnswerUs;
    bool chunked_ = false;
    bool failed_ = false;
};

void send_json(BrowserResponse& response, void (*write)(solar::Json& json)) {
    response.start(200, solar::kJsonType, solar::kNoStore, "");
    solar::Out out(response);
    solar::Json json(out);
    write(json);
    out.finish();
    response.finish();
}

template <size_t N>
std::optional<std::string_view> header(httpd_req_t* request, const char* name, char (&value)[N]) {
    const esp_err_t error = httpd_req_get_hdr_value_str(request, name, value, N);
    if (error == ESP_ERR_NOT_FOUND) return std::nullopt;
    return error == ESP_OK ? value : "";
}

solar::Method method_of(const httpd_req_t* request) {
    switch (request->method) {
        case HTTP_GET: return solar::Method::kGet;
        case HTTP_HEAD: return solar::Method::kHead;
        case HTTP_POST: return solar::Method::kPost;
        default: return solar::Method::kOther;
    }
}

bool read_body(httpd_req_t* request, std::string_view& body) {
    size_t length = 0;
    while (length < request->content_len) {
        const int received = httpd_req_recv(request, body_buffer + length, request->content_len - length);
        if (received <= 0) return false;
        length += received;
    }
    body = {body_buffer, length};
    return true;
}

const char* browser_address(int socket, char (&text)[INET_ADDRSTRLEN]) {
    sockaddr_in address = {};
    socklen_t length = sizeof address;
    getpeername(socket, reinterpret_cast<sockaddr*>(&address), &length);
    return inet_ntoa_r(address.sin_addr, text, sizeof text);
}

esp_err_t hand_over(httpd_req_t* request, solar::Dashboard::Next what) {
    httpd_req_t* copy = nullptr;
    if (httpd_req_async_handler_begin(request, &copy) == ESP_OK) {
        connection(httpd_req_to_sockfd(request)).opened_us = INT64_MAX;
        if (g_check(copy, what)) return ESP_OK;
        httpd_req_async_handler_complete(copy);
    }
    BrowserResponse response(request);
    solar::send_json_error(response, 503, "another check is running already");
    response.finish();
    return ESP_FAIL;
}

esp_err_t answer(httpd_req_t* request) {
    g_asked_s = uptime_s();
    char host[128], origin[128], fetch_site[16], content_type[64], client[INET_ADDRSTRLEN];
    solar::Request asked;
    asked.method = method_of(request);
    asked.target = request->uri;
    asked.host = header(request, "Host", host);
    asked.origin = header(request, "Origin", origin);
    asked.fetch_site = header(request, "Sec-Fetch-Site", fetch_site);
    asked.cookies = header(request, "Cookie", g_cookies).value_or("");
    asked.content_type = header(request, "Content-Type", content_type).value_or("");
    asked.client = browser_address(httpd_req_to_sockfd(request), client);
    asked.body_too_large = request->content_len > sizeof body_buffer;
    if (!asked.body_too_large && !read_body(request, asked.body)) return ESP_FAIL;

    BrowserResponse response(request);
    if (g_setup) {
        const bool done = g_setup->answer(asked, response);
        response.finish();
        if (done) g_setup_done();
        return ESP_FAIL;
    }
#if CONFIG_SM_PROBE
    if (asked.target.substr(0, asked.target.find('?')) == "/probe") {
        send_json(response, probe::report);
        return ESP_FAIL;
    }
#endif
    const solar::Dashboard::Next next = g_dashboard->answer(asked, response);
    if (next != solar::Dashboard::Next::kDone) return hand_over(request, next);
    response.finish();
    return ESP_FAIL;
}

int receive(httpd_handle_t, int socket, char* buffer, size_t length, int flags) {
    const int64_t now = esp_timer_get_time();
    int64_t& deadline = connection(socket).request_deadline_us;
    if (!deadline) {
        g_alive_s = uptime_s();
        deadline = now + kRequestUs;
    }
    const int received = now < deadline ? recv(socket, buffer, length, flags) : -1;
    return received < 0 ? HTTPD_SOCK_ERR_FAIL : received;
}

esp_err_t on_connect(httpd_handle_t server, int socket) {
    const int on = 1;
    setsockopt(socket, IPPROTO_TCP, TCP_NODELAY, &on, sizeof on);
    connection(socket) = {esp_timer_get_time(), 0};
    return httpd_sess_set_recv_override(server, socket, receive);
}

/// ESP-IDF doesn't close a connection whose counter is 0, as all are until the first request after a restart.
void close_unused_connections(void*) {
    g_sweep_queued = false;
    g_alive_s = uptime_s();
    int sockets[kBrowserSockets];
    size_t count = kBrowserSockets;
    if (httpd_get_client_list(g_server, &count, sockets) != ESP_OK) return;
    const int64_t oldest = esp_timer_get_time() - kUnusedConnectionUs;
    for (size_t i = 0; i < count; ++i) {
        if (connection(sockets[i]).opened_us >= oldest) continue;
        httpd_sess_update_lru_counter(g_server, sockets[i]);
        httpd_sess_trigger_close(g_server, sockets[i]);
    }
}

void start() {
    httpd_config_t config = HTTPD_DEFAULT_CONFIG();
    config.stack_size = 10 * 1024;
    config.max_open_sockets = kBrowserSockets;
    config.max_uri_handlers = 1;
    config.backlog_conn = CONFIG_LWIP_TCP_ACCEPTMBOX_SIZE;
    config.open_fn = on_connect;
    config.uri_match_fn = httpd_uri_match_wildcard;
    esp_log_level_set("httpd_uri", ESP_LOG_ERROR);
    ESP_ERROR_CHECK(httpd_start(&g_server, &config));
    httpd_uri_t everything = {};
    everything.uri = "/*";
    everything.method = static_cast<httpd_method_t>(HTTP_ANY);
    everything.handler = answer;
    ESP_ERROR_CHECK(httpd_register_uri_handler(g_server, &everything));

    const auto sweep = [](void*) {
        if (g_sweep_queued.exchange(true)) return;
        if (httpd_queue_work(g_server, close_unused_connections, nullptr) != ESP_OK) g_sweep_queued = false;
    };
    ESP_ERROR_CHECK(esp_timer_start_periodic(make_timer("web", sweep), kSweepEveryUs));
    watch::require("the web server hangs", alive, 2 * kHangSeconds);
    ESP_LOGI(kTag, "version %s ready on port %u", version(), config.server_port);
}

}

char body_buffer[solar::kMaxBodyBytes];

const char* version() { return esp_app_get_description()->version; }

void start_dashboard(solar::Dashboard& dashboard, bool (*check)(httpd_req_t* request, solar::Dashboard::Next what)) {
    g_dashboard = &dashboard;
    g_check = check;
    start();
}

void answer_check(httpd_req_t* request, void (*write)(solar::Json& json)) {
    const int socket = httpd_req_to_sockfd(request);
    BrowserResponse response(request, BrowserResponse::Limit::kPiece);
    send_json(response, write);
    httpd_req_async_handler_complete(request);
    httpd_sess_trigger_close(g_server, socket);
}

void start_setup(solar::SetupSite& site, void (*done)()) {
    g_setup = &site;
    g_setup_done = done;
    start();
}

bool alive() { return g_server && seconds_since(g_alive_s) < kHangSeconds; }

uint32_t idle_seconds() { return seconds_since(g_asked_s); }

}
