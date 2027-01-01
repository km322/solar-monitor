#pragma once

#include <cstddef>
#include <cstdint>
#include <optional>
#include <string_view>

namespace solar {

class BodySink {
   public:
    /// Takes the next piece, of any size. False stops the request.
    virtual bool on_body(std::string_view piece) = 0;

   protected:
    ~BodySink() = default;
};

/// How one HTTPS request ended. kStopped: the sink wanted no more, or the request was refused before it was sent.
enum class Outcome : uint8_t { kOk, kUnreachable, kTlsFailed, kTooSlow, kBadReply, kStopped };

class WebSink : public BodySink {
   public:
    /// One header of the reply. All of them come before the body, and one that is too long is left out.
    virtual void on_header(std::string_view name, std::string_view value) = 0;

   protected:
    ~WebSink() = default;
};

struct WebRequest {
    /// "https://host/path?query". The sink may change the text that this points to.
    std::string_view url;
    /// Whole lines, each ending in "\r\n", or "".
    std::string_view headers;
    /// What a POST sends. Without it, this is a GET.
    std::optional<std::string_view> body;
    /// For all of it. One network step may take 45 seconds.
    uint32_t total_ms = 60'000;
};

/// `status` is there as soon as the headers are, so also when the sink then stopped the body.
struct WebReply {
    Outcome outcome = Outcome::kUnreachable;
    int status = 0;
};

/// HTTPS to a website, whose certificate must be valid now, for its name and from a known authority. The PVS's Transport
/// can't ask for that. Needs a clock that is set.
class Internet {
   public:
    static constexpr size_t kMaxHeaderBytes = 4096;

    /// One request. Does not follow a redirect. Reads nothing of `request` anymore once the reply begins.
    virtual WebReply ask(const WebRequest& request, WebSink& sink) = 0;

   protected:
    ~Internet() = default;
};

}
