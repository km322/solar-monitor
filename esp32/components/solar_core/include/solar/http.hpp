#pragma once

#include <optional>
#include <string_view>

#include "solar/json.hpp"
#include "solar/roof.hpp"
#include "solar/types.hpp"

namespace solar {

enum class Method : uint8_t { kGet, kHead, kPost, kOther };

struct Request {
    Method method = Method::kGet;
    /// Path and query as sent.
    std::string_view target;
    std::optional<std::string_view> host, origin, fetch_site;
    std::string_view cookies;
    std::string_view content_type;
    /// The browser's IP address.
    std::string_view client;
    /// Whole, or empty when it is larger than kMaxBodyBytes.
    std::string_view body;
    bool body_too_large = false;
};

inline constexpr size_t kMaxBodyBytes = kMaxRoofBytes;
inline constexpr size_t kMaxFormBytes = 2048;

inline constexpr char kHtmlType[] = "text/html; charset=utf-8";
inline constexpr char kJsonType[] = "application/json";
inline constexpr char kNoStore[] = "no-store";

/// An answer to a browser. It adds the headers that every answer has. write() is also false after 15 seconds, and for a
/// HEAD.
class Response : public Sink {
   public:
    /// `headers` is more whole lines, each ending in "\r\n", or "".
    virtual void start(int status, const char* type, const char* cache_control, std::string_view headers) = 0;

    /// Answers with one of the dashboard's files. False, and nothing is sent, if there is none of this name.
    virtual bool send_file(std::string_view name) = 0;

    /// Gives the browser another 15 seconds.
    virtual void allow_more_time() = 0;

   protected:
    ~Response() = default;
};

/// An IP address, "localhost" or a ".local" name, with or without a port. Stops a web page that points its
/// own name at the board from reading the dashboard.
bool allowed_host(std::optional<std::string_view> host);

/// Whether a POST came from the board's own pages, or not from a browser.
bool same_origin(const Request& request);

/// "192.168.1.50" as 0xC0A80132.
std::optional<uint32_t> parse_ipv4(std::string_view text);

/// `cookie` is a Set-Cookie value, or "".
void redirect(Response& response, std::string_view location, std::string_view cookie = {});

/// Works without an Out, because the caller's stack may have one already. `message` has at most 110 bytes and nothing
/// to escape.
void send_json_error(Response& response, int status, const char* message);

/// Decodes %XX, and "+" as a space where `plus_is_space`. False if `out` is too small, and then it has what fits.
bool decode_url(std::string_view text, bool plus_is_space, char* out, size_t room, size_t& length);

/// kBad: longer than there is room for, or with a zero byte in it.
enum class Field : uint8_t { kMissing, kRead, kBad };

Field read_field(std::string_view form, std::string_view name, char* out, size_t room);

/// The first value of a form field or query parameter. `value` changes only with kRead.
template <size_t N>
Field read_field(std::string_view form, std::string_view name, Text<N>& value) {
    char text[N];
    const Field field = read_field(form, name, text, N);
    if (field == Field::kRead) value.assign(text);
    return field;
}

}
