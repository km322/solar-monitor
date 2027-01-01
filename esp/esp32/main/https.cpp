#include "https.hpp"

#include <fcntl.h>
#include <netdb.h>
#include <sys/socket.h>
#include <unistd.h>

#include <algorithm>
#include <cerrno>
#include <cstdio>
#include <memory>
#include <new>

#include "esp_crt_bundle.h"
#include "esp_log.h"
#include "esp_task_wdt.h"
#include "esp_timer.h"
#include "http_parser.h"
#include "mbedtls/ssl.h"
#include "net_common.hpp"
#include "psa/crypto.h"

namespace https {
namespace {

using solar::Outcome;

constexpr char kTag[] = "https";
constexpr std::string_view kScheme = "https://";
constexpr size_t kMaxBodyBytes = 4 * 1024 * 1024;
constexpr size_t kPieceBytes = 1024;
constexpr uint32_t kStepMs = 45'000;

int64_t now_ms() { return esp_timer_get_time() / 1000; }

/// Gives up once a step takes `limits.step_ms`, or all of them `limits.total_ms`.
class Socket {
   public:
    explicit Socket(const Limits& limits) : step_ms_(limits.step_ms), deadline_ms_(now_ms() + limits.total_ms) {}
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
        esp_task_wdt_reset();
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

    /// With a name, the certificate must be for it and from a known authority.
    int handshake(const char* name) {
        int error = mbedtls_ssl_config_defaults(&config_, MBEDTLS_SSL_IS_CLIENT, MBEDTLS_SSL_TRANSPORT_STREAM,
                                                MBEDTLS_SSL_PRESET_DEFAULT);
        if (error) return error;
        mbedtls_ssl_conf_authmode(&config_, name ? MBEDTLS_SSL_VERIFY_REQUIRED : MBEDTLS_SSL_VERIFY_NONE);
        if (name && esp_crt_bundle_attach(&config_) != ESP_OK) return MBEDTLS_ERR_SSL_INTERNAL_ERROR;
        if ((error = mbedtls_ssl_setup(&ssl_, &config_))) return error;
        if (name && (error = mbedtls_ssl_set_hostname(&ssl_, name))) return error;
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
    ReplyReader(solar::WebSink& sink, solar::WebReply& reply, char* value, size_t room)
        : sink_(sink), reply_(reply), value_(value), room_(room) {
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
        append(name_, sizeof name_, name_bytes_, text);
        return 0;
    }

    int on_value(std::string_view text) {
        in_value_ = true;
        append(value_, room_, value_bytes_, text);
        return 0;
    }

    int on_body(std::string_view text) {
        body_bytes_ += text.size();
        if (body_bytes_ > kMaxBodyBytes) return 1;
        stopped_ = !sink_.on_body(text);
        return stopped_;
    }

    void finish_header() {
        if (in_value_ && name_bytes_ <= sizeof name_ && value_bytes_ <= room_) {
            sink_.on_header({name_, name_bytes_}, {value_, value_bytes_});
        }
        name_bytes_ = value_bytes_ = 0;
        in_value_ = false;
    }

    /// `used` goes on counting past `room`, which marks a text that is too long.
    static void append(char* field, size_t room, size_t& used, std::string_view text) {
        if (used + text.size() <= room) text.copy(field + used, text.size());
        used += text.size();
    }

    solar::WebSink& sink_;
    solar::WebReply& reply_;
    size_t body_bytes_ = 0;
    http_parser parser_;
    http_parser_settings settings_;
    char name_[24];
    size_t name_bytes_ = 0;
    char* const value_;
    const size_t room_;
    size_t value_bytes_ = 0;
    bool in_value_ = false;
    bool complete_ = false;
    bool stopped_ = false;
};

Outcome after_error(int error) { return error == MBEDTLS_ERR_SSL_TIMEOUT ? Outcome::kTooSlow : Outcome::kUnreachable; }

Outcome talk(const solar::Host& host, Certificate certificate, const Limits& limits,
             std::initializer_list<std::string_view> request, ReplyReader& reader) {
    if (psa_crypto_init() != PSA_SUCCESS) return Outcome::kTlsFailed;
    Socket socket(limits);
    if (!socket.connect_to(host)) return Outcome::kUnreachable;
    const solar::Host name(host.view().substr(0, host.view().find(':')));
    Tls tls(socket);
    if (const int error = tls.handshake(certificate == Certificate::kChecked ? name.c_str() : nullptr)) {
        ESP_LOGW(kTag, "secure connection failed: -0x%04x", -error);
        return error == MBEDTLS_ERR_SSL_TIMEOUT ? Outcome::kTooSlow : Outcome::kTlsFailed;
    }
    for (const std::string_view part : request) {
        if (const int error = tls.write_all(part)) return after_error(error);
    }
    char piece[kPieceBytes];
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

solar::WebReply exchange(const solar::Host& host, Certificate certificate, const Limits& limits,
                         std::initializer_list<std::string_view> request, char* value, size_t room,
                         solar::WebSink& sink) {
    solar::WebReply reply;
    ReplyReader reader(sink, reply, value, room);
    esp_task_wdt_reset();
    reply.outcome = talk(host, certificate, limits, request, reader);
    esp_task_wdt_reset();
    return reply;
}

solar::WebReply Internet::ask(const solar::WebRequest& request, solar::WebSink& sink) {
    std::string_view rest = request.url;
    if (rest.substr(0, kScheme.size()) != kScheme) return {Outcome::kStopped};
    rest.remove_prefix(kScheme.size());
    const std::string_view name = rest.substr(0, rest.find_first_of("/?"));
    const std::string_view path = rest.substr(name.size());
    const std::unique_ptr<char[]> value(new (std::nothrow) char[kMaxHeaderBytes]);
    if (name.size() >= solar::kHostBytes || path.empty() || path[0] != '/' || !value) return {Outcome::kStopped};
    char length[40] = "";
    if (request.body) {
        std::snprintf(length, sizeof length, "Content-Length: %u\r\n", static_cast<unsigned>(request.body->size()));
    }
    return exchange(solar::Host(name), Certificate::kChecked, {kStepMs, request.total_ms},
                    {request.body ? "POST " : "GET ", path, " HTTP/1.1\r\nHost: ", name,
                     "\r\nAccept-Encoding: identity\r\nConnection: close\r\n", length, request.headers, "\r\n",
                     request.body.value_or("")},
                    value.get(), kMaxHeaderBytes, sink);
}

}
