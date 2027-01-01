#include "pvs_link.hpp"

#include <strings.h>

#include "esp_log.h"
#include "https.hpp"

namespace pvs {
namespace {

using solar::Reply;

constexpr char kTag[] = "pvs";

/// Keeps the cookie called "session" and hands on the body.
class SessionReader final : public solar::WebSink {
   public:
    SessionReader(solar::BodySink& body, Reply& reply) : body_(body), reply_(reply) {}

    bool on_body(std::string_view piece) override { return body_.on_body(piece); }

    void on_header(std::string_view name, std::string_view value) override {
        constexpr std::string_view kHeader = "set-cookie";
        constexpr std::string_view kCookie = "session=";
        if (name.size() != kHeader.size() || strncasecmp(name.data(), kHeader.data(), kHeader.size()) != 0) return;
        if (value.substr(0, kCookie.size()) != kCookie) return;
        value.remove_prefix(kCookie.size());
        value = value.substr(0, value.find(';'));
        if (value.size() < sizeof reply_.session) reply_.session[value.copy(reply_.session, value.size())] = '\0';
    }

   private:
    solar::BodySink& body_;
    Reply& reply_;
};

}

Reply Link::get(const solar::Host& host, const char* path, const char* header, uint32_t step_ms,
                solar::BodySink& body) {
    Reply reply;
    if (!solar::request_allowed(path)) {
        ESP_LOGE(kTag, "refused a request that is not a plain read");
        reply.outcome = Reply::Outcome::kStopped;
        return reply;
    }
    SessionReader reader(body, reply);
    char value[160];
    const solar::WebReply web = https::exchange(
        host, https::Certificate::kIgnored, {step_ms, 2 * step_ms},
        {"GET ", path, " HTTP/1.1\r\nHost: ", host.view(),
         "\r\nAccept-Encoding: identity\r\nConnection: close\r\n", header, "\r\n"},
        value, sizeof value, reader);
    reply.outcome = web.outcome;
    reply.status = web.status;
    return reply;
}

}
