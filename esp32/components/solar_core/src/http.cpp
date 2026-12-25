#include "solar/http.hpp"

#include <cstring>

#include "text.hpp"

namespace solar {

bool allowed_host(std::optional<std::string_view> host) {
    if (!host) return true;
    if (starts_with(*host, "[")) {
        const std::string_view address = host->substr(1, host->find(']') - 1);
        return address.find(':') != std::string_view::npos &&
               address.find_first_not_of("0123456789abcdefABCDEF:.") == std::string_view::npos;
    }
    std::string_view name = host->substr(0, host->find(':'));
    while (!name.empty() && name.back() == '.') name.remove_suffix(1);
    return same_ignoring_case(name, "localhost") || is_local_name(name) || parse_ipv4(name);
}

bool same_origin(const Request& request) {
    const auto& site = request.fetch_site;
    if (site && *site != "same-origin" && *site != "none") return false;
    if (!request.origin || (*request.origin == "null" && site == "same-origin")) return true;
    for (const std::string_view scheme : {"http://", "https://"}) {
        if (starts_with(*request.origin, scheme)) {
            const std::string_view address = request.origin->substr(scheme.size());
            return request.host && !request.host->empty() && same_ignoring_case(address, *request.host);
        }
    }
    return false;
}

std::optional<uint32_t> parse_ipv4(std::string_view text) {
    uint32_t address = 0;
    for (int part = 0; part < 4; ++part) {
        const std::string_view number = text.substr(0, text.find('.'));
        const std::optional<int> value = parse_digits(number);
        if (!value || *value > 255 || (number.size() > 1 && number[0] == '0')) return std::nullopt;
        if ((number.size() == text.size()) != (part == 3)) return std::nullopt;
        if (part < 3) text.remove_prefix(number.size() + 1);
        address = address << 8 | static_cast<uint32_t>(*value);
    }
    return address;
}

void redirect(Response& response, std::string_view location, std::string_view cookie) {
    Text<224> headers;
    headers.append("Location: ");
    headers.append(location);
    if (!cookie.empty()) {
        headers.append("\r\nSet-Cookie: ");
        headers.append(cookie);
    }
    headers.append("\r\n");
    response.start(303, "text/plain", kNoStore, headers.view());
}

void send_json_error(Response& response, int status, const char* message) {
    response.start(status, kJsonType, kNoStore, "");
    Text<128> body(R"({"error": ")");
    body.append(message);
    body.append("\"}");
    response.write(body.view());
}

bool decode_url(std::string_view text, bool plus_is_space, char* out, size_t room, size_t& length) {
    length = 0;
    for (size_t i = 0; i < text.size(); ++i) {
        if (length == room) return false;
        char c = text[i];
        if (c == '+' && plus_is_space) c = ' ';
        if (c == '%' && i + 2 < text.size()) {
            const int high = hex_digit(text[i + 1]);
            const int low = hex_digit(text[i + 2]);
            if (high >= 0 && low >= 0) {
                c = static_cast<char>(high << 4 | low);
                i += 2;
            }
        }
        out[length++] = c;
    }
    return true;
}

Field read_field(std::string_view form, std::string_view name, char* out, size_t room) {
    while (!form.empty()) {
        const std::string_view field = form.substr(0, form.find('&'));
        form.remove_prefix(field.size() < form.size() ? field.size() + 1 : field.size());
        const size_t equals = field.find('=');
        if (equals == std::string_view::npos || field.substr(0, equals) != name) continue;
        size_t length = 0;
        if (!decode_url(field.substr(equals + 1), true, out, room - 1, length)) return Field::kBad;
        out[length] = '\0';
        return std::memchr(out, '\0', length) ? Field::kBad : Field::kRead;
    }
    return Field::kMissing;
}

}
