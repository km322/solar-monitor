#include "pvs_link.hpp"

#include <fcntl.h>
#include <netdb.h>
#include <strings.h>
#include <sys/socket.h>
#include <unistd.h>

#include <algorithm>
#include <cerrno>
#include <cstdio>
#include <cstring>

#include "esp_log.h"
#include "esp_task_wdt.h"
#include "esp_timer.h"
#include "http_parser.h"
#include "mbedtls/ssl.h"
#include "net_common.hpp"
#include "psa/crypto.h"

namespace pvs {
namespace {

using solar::Reply;
using Outcome = solar::Reply::Outcome;

constexpr char kTag[] = "pvs";
constexpr size_t kMaxBodyBytes = 4 * 1024 * 1024;
constexpr size_t kPieceBytes = 1024;

int64_t now_ms() { return esp_timer_get_time() / 1000; }

void feed_watchdog() {
    if (esp_task_wdt_status(nullptr) == ESP_OK) esp_task_wdt_reset();
}

class Socket {
   public:
    Socket(uint32_t step_ms, int64_t deadline_ms) : step_ms_(step_ms), deadline_ms_(deadline_ms) {}
    Socket(const Socket&) = delete;
    Socket& operator=(const Socket&) = delete;
    ~Socket() {
        if (fd_ >= 0) close(fd_);
    }

    bool connect_to(const solar::Host& host) {
        const std::string_view text = host.view();
        const size_t colon = text.find(':');
        const solar::Host name(text.substr(0, colon));
        const solar::Text<8> port(colon == text.npos ? "443" : text.substr(colon + 1));
        addrinfo hints = {};
        hints.ai_family = AF_INET;
        hints.ai_socktype = SOCK_STREAM;
        addrinfo* found = nullptr;
        if (getaddrinfo(name.c_str(), port.c_str(), &hints, &found) != 0 || !found) return false;
        fd_ = socket(found->ai_family, found->ai_socktype, 0);
        const bool connecting = fd_ >= 0 && fcntl(fd_, F_SETFL, O_NONBLOCK) == 0 &&
                                (connect(fd_, found->ai_addr, found->ai_addrlen) == 0 || errno == EINPROGRESS);
        freeaddrinfo(found);
        return connecting && wait(true) && net::is_connected(fd_);
    }

    bool wait(bool to_write) {
        feed_watchdog();
        const int64_t left = std::min<int64_t>(step_ms_, deadline_ms_ - now_ms());
        if (left <= 0) return false;
        timeval timeout = {.tv_sec = static_cast<time_t>(left / 1000),
                           .tv_usec = static_cast<suseconds_t>(left % 1000 * 1000)};
        fd_set ready;
        FD_ZERO(&ready);
        FD_SET(fd_, &ready);
        return select(fd_ + 1, to_write ? nullptr : &ready, to_write ? &ready : nullptr, nullptr, &timeout) == 1;
    }

    static int send_for_tls(void* self, const unsigned char* data, size_t length) {
        const int sent = send(static_cast<Socket*>(self)->fd_, data, length, 0);
        if (sent >= 0) return sent;
        return would_block() ? MBEDTLS_ERR_SSL_WANT_WRITE : MBEDTLS_ERR_SSL_CONN_EOF;
    }

    static int receive_for_tls(void* self, unsigned char* data, size_t length) {
        const int received = recv(static_cast<Socket*>(self)->fd_, data, length, 0);
        if (received >= 0) return received;
        return would_block() ? MBEDTLS_ERR_SSL_WANT_READ : MBEDTLS_ERR_SSL_CONN_EOF;
    }

   private:
    static bool would_block() { return errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR; }

    int fd_ = -1;
    uint32_t step_ms_;
    int64_t deadline_ms_;
};

class Tls {
   public:
    explicit Tls(Socket& socket) : socket_(socket) {
        mbedtls_ssl_init(&ssl_);
        mbedtls_ssl_config_init(&config_);
    }
    Tls(const Tls&) = delete;
    Tls& operator=(const Tls&) = delete;
    ~Tls() {
        mbedtls_ssl_free(&ssl_);
        mbedtls_ssl_config_free(&config_);
    }

    int handshake() {
        int error = mbedtls_ssl_config_defaults(&config_, MBEDTLS_SSL_IS_CLIENT, MBEDTLS_SSL_TRANSPORT_STREAM,
                                                MBEDTLS_SSL_PRESET_DEFAULT);
        if (error) return error;
        mbedtls_ssl_conf_authmode(&config_, MBEDTLS_SSL_VERIFY_NONE);
        if ((error = mbedtls_ssl_setup(&ssl_, &config_))) return error;
        mbedtls_ssl_set_bio(&ssl_, &socket_, Socket::send_for_tls, Socket::receive_for_tls, nullptr);
        return retry([this] { return mbedtls_ssl_handshake(&ssl_); });
    }

    int write_all(std::string_view text) {
        while (!text.empty()) {
            const int written = retry([&] {
                return mbedtls_ssl_write(&ssl_, reinterpret_cast<const unsigned char*>(text.data()), text.size());
            });
            if (written < 0) return written;
            text.remove_prefix(written);
        }
        return 0;
    }

    int read(char* buffer, size_t length) {
        const int got =
            retry([&] { return mbedtls_ssl_read(&ssl_, reinterpret_cast<unsigned char*>(buffer), length); });
        return got == MBEDTLS_ERR_SSL_PEER_CLOSE_NOTIFY || got == MBEDTLS_ERR_SSL_CONN_EOF ? 0 : got;
    }

    void say_goodbye() { mbedtls_ssl_close_notify(&ssl_); }

   private:
    template <typename Step>
    int retry(Step step) {
        while (true) {
            const int result = step();
            if (result != MBEDTLS_ERR_SSL_WANT_READ && result != MBEDTLS_ERR_SSL_WANT_WRITE) return result;
            if (!socket_.wait(result == MBEDTLS_ERR_SSL_WANT_WRITE)) return MBEDTLS_ERR_SSL_TIMEOUT;
        }
    }

    Socket& socket_;
    mbedtls_ssl_context ssl_;
    mbedtls_ssl_config config_;
};

class ReplyReader {
   public:
    ReplyReader(solar::BodySink& sink, Reply& reply) : sink_(sink), reply_(reply) {
        http_parser_init(&parser_, HTTP_RESPONSE);
        parser_.data = this;
        http_parser_settings_init(&settings_);
        settings_.on_header_field = [](http_parser* p, const char* text, size_t length) {
            return self(p).on_name({text, length});
        };
        settings_.on_header_value = [](http_parser* p, const char* text, size_t length) {
            return self(p).on_value({text, length});
        };
        settings_.on_headers_complete = [](http_parser* p) {
            self(p).finish_header();
            self(p).reply_.status = p->status_code;
            return 0;
        };
        settings_.on_body = [](http_parser* p, const char* text, size_t length) {
            return self(p).on_body({text, length});
        };
        settings_.on_message_complete = [](http_parser* p) {
            self(p).complete_ = true;
            return 0;
        };
    }

    bool feed(std::string_view piece) {
        return http_parser_execute(&parser_, &settings_, piece.data(), piece.size()) == piece.size() &&
               HTTP_PARSER_ERRNO(&parser_) == HPE_OK;
    }
    bool complete() const { return complete_; }
    bool stopped() const { return stopped_; }

   private:
    static ReplyReader& self(http_parser* parser) { return *static_cast<ReplyReader*>(parser->data); }

    int on_name(std::string_view text) {
        if (in_value_) finish_header();
        append(name_, text);
        return 0;
    }

    int on_value(std::string_view text) {
        in_value_ = true;
        append(value_, text);
        return 0;
    }

    int on_body(std::string_view text) {
        body_bytes_ += text.size();
        if (body_bytes_ > kMaxBodyBytes) return 1;
        stopped_ = !sink_.on_body(text);
        return stopped_;
    }

    void finish_header() {
        constexpr std::string_view kCookie = "session=";
        std::string_view value = value_;
        if (strcasecmp(name_, "set-cookie") == 0 && value.substr(0, kCookie.size()) == kCookie) {
            value.remove_prefix(kCookie.size());
            value = value.substr(0, value.find(';'));
            if (value.size() < sizeof reply_.session) {
                reply_.session[value.copy(reply_.session, value.size())] = '\0';
            }
        }
        name_[0] = value_[0] = '\0';
        in_value_ = false;
    }

    template <size_t N>
    static void append(char (&field)[N], std::string_view text) {
        const size_t used = std::strlen(field);
        field[used + text.copy(field + used, N - 1 - used)] = '\0';
    }

    solar::BodySink& sink_;
    Reply& reply_;
    size_t body_bytes_ = 0;
    http_parser parser_;
    http_parser_settings settings_;
    char name_[24] = "";
    char value_[160] = "";
    bool in_value_ = false;
    bool complete_ = false;
    bool stopped_ = false;
};

Outcome after_error(int error) { return error == MBEDTLS_ERR_SSL_TIMEOUT ? Outcome::kTooSlow : Outcome::kUnreachable; }

Outcome fetch(const solar::Host& host, const char* path, const char* header, uint32_t step_ms, solar::BodySink& body,
              Reply& reply) {
    if (!solar::request_allowed(path)) {
        ESP_LOGE(kTag, "refused a request that is not a plain read");
        return Outcome::kStopped;
    }
    if (psa_crypto_init() != PSA_SUCCESS) return Outcome::kTlsFailed;
    Socket socket(step_ms, now_ms() + 2 * step_ms);
    if (!socket.connect_to(host)) return Outcome::kUnreachable;
    Tls tls(socket);
    if (const int error = tls.handshake()) {
        ESP_LOGW(kTag, "secure connection failed: -0x%04x", -error);
        return error == MBEDTLS_ERR_SSL_TIMEOUT ? Outcome::kTooSlow : Outcome::kTlsFailed;
    }

    char piece[kPieceBytes];
    const int length = std::snprintf(piece, sizeof piece,
                                     "GET %s HTTP/1.1\r\nHost: %s\r\nAccept-Encoding: identity\r\n"
                                     "Connection: close\r\n%s\r\n",
                                     path, host.c_str(), header);
    if (length < 0 || length >= static_cast<int>(sizeof piece)) return Outcome::kBadReply;
    if (const int error = tls.write_all({piece, static_cast<size_t>(length)})) return after_error(error);

    ReplyReader reader(body, reply);
    while (!reader.complete()) {
        const int got = tls.read(piece, sizeof piece);
        if (got < 0) return after_error(got);
        if (!reader.feed({piece, static_cast<size_t>(got)})) {
            return reader.stopped() ? Outcome::kStopped : Outcome::kBadReply;
        }
        if (got == 0) break;
    }
    if (!reader.complete()) return Outcome::kUnreachable;
    tls.say_goodbye();
    return Outcome::kOk;
}

}

Reply Link::get(const solar::Host& host, const char* path, const char* header, uint32_t step_ms,
                solar::BodySink& body) {
    Reply reply;
    feed_watchdog();
    reply.outcome = fetch(host, path, header, step_ms, body, reply);
    feed_watchdog();
    return reply;
}

}
