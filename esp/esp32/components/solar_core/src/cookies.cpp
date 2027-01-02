#include "solar/cookies.hpp"

#include <algorithm>
#include <cstring>

#include "solar/timezone.hpp"
#include "text.hpp"

namespace solar {
namespace {

constexpr char kHostOnly = '=';
constexpr char kWithSubdomains = '*';

bool in_domain(std::string_view host, std::string_view domain) {
    if (host.size() == domain.size()) return same_ignoring_case(host, domain);
    return host.size() > domain.size() && host[host.size() - domain.size() - 1] == '.' &&
           same_ignoring_case(host.substr(host.size() - domain.size()), domain);
}

bool in_path(std::string_view path, std::string_view start) {
    return starts_with(path, start) &&
           (path.size() == start.size() || start.back() == '/' || path[start.size()] == '/');
}

int month_number(std::string_view name) {
    int month = 12;
    while (month > 0 && !same_ignoring_case(month_name(month).substr(0, 3), name)) --month;
    return month;
}

/// "Thu, 01 Jan 2026 00:00:00 GMT", also with "-" in the date or a year of two digits. Nothing for anything else.
std::optional<Time> parse_cookie_time(std::string_view text) {
    text.remove_prefix(std::min(text.find(',') + 1, text.size()));
    std::string_view parts[6];
    for (std::string_view& part : parts) {
        text = text.substr(std::min(text.find_first_not_of(" -:"), text.size()));
        part = text.substr(0, text.find_first_of(" -:"));
        text.remove_prefix(part.size());
    }
    const auto [day, month_text, year, hour, minute, second] = parts;
    const int month = month_number(month_text);
    const auto d = parse_digits(day), y = parse_digits(year), h = parse_digits(hour), m = parse_digits(minute),
               s = parse_digits(second);
    if (!d || !month || !y || *y > 9999 || !h || !m || !s || *d > 31) return std::nullopt;
    const int full_year = *y < 70 ? *y + 2000 : *y < 100 ? *y + 1900 : *y;
    const int32_t days = days_from_epoch({static_cast<int16_t>(full_year), static_cast<uint8_t>(month), 1}) + *d - 1;
    return Time{days} * kDaySeconds + Time{*h} * kHourSeconds + Time{*m} * 60 + *s;
}

}

bool CookieJar::store(std::string_view host, std::string_view path, std::string_view header, Time now) {
    if (header.find('\0') != header.npos) return true;
    const std::string_view pair = trimmed(take_part(header, ';'));
    if (pair.find('=') == pair.npos || pair[0] == '=') return true;
    std::string_view domain = host;
    std::string_view cookie_path = path.substr(0, std::max<size_t>(path.rfind('/'), 1));
    bool host_only = true;
    std::optional<bool> expired_by_age;
    bool expired = false;
    while (!header.empty()) {
        std::string_view value = take_part(header, ';');
        const std::string_view name = trimmed(take_part(value, '='));
        value = trimmed(value);
        if (same_ignoring_case(name, "domain") && !value.empty()) {
            domain = value.substr(value[0] == '.');
            host_only = false;
        } else if (same_ignoring_case(name, "path") && starts_with(value, "/")) {
            cookie_path = value;
        } else if (same_ignoring_case(name, "max-age") && !value.empty()) {
            expired_by_age = value[0] == '-' || parse_digits(value) == 0;
        } else if (same_ignoring_case(name, "expires")) {
            expired = parse_cookie_time(value).value_or(now + 1) <= now;
        }
    }
    if (domain.find('.') == domain.npos || !in_domain(host, domain)) return true;
    expired = expired_by_age.value_or(expired);

    const Cookie added{domain, cookie_path, pair, host_only};
    size_t start = 0;
    size_t end = 0;
    while (end < used_) {
        start = end;
        const Cookie old = read(end);
        if (old.name() == added.name() && old.path == cookie_path && same_ignoring_case(old.domain, domain)) break;
        start = end;
    }
    const size_t length = expired ? 0 : 4 + domain.size() + cookie_path.size() + pair.size();
    if (used_ - (end - start) + length > kBytes) return false;
    std::memmove(text_ + start + length, text_ + end, used_ - end);
    used_ = used_ - (end - start) + length;
    if (expired) return true;
    char* to = text_ + start;
    *to++ = host_only ? kHostOnly : kWithSubdomains;
    for (const std::string_view part : {domain, cookie_path, pair}) {
        to = std::copy(part.begin(), part.end(), to);
        *to++ = '\0';
    }
    return true;
}

std::optional<std::string_view> CookieJar::next(std::string_view host, std::string_view path, size_t& at) const {
    while (at < used_) {
        const Cookie cookie = read(at);
        const bool for_host = cookie.host_only ? same_ignoring_case(host, cookie.domain) : in_domain(host, cookie.domain);
        if (for_host && in_path(path, cookie.path)) return cookie.pair;
    }
    return std::nullopt;
}

std::string_view CookieJar::value_of(std::string_view name_start) const {
    for (size_t at = 0; at < used_;) {
        const Cookie cookie = read(at);
        if (starts_with(cookie.pair, name_start)) return cookie.pair.substr(cookie.name().size() + 1);
    }
    return {};
}

CookieJar::Cookie CookieJar::read(size_t& at) const {
    Cookie cookie;
    cookie.host_only = text_[at++] == kHostOnly;
    for (std::string_view* part : {&cookie.domain, &cookie.path, &cookie.pair}) {
        *part = {text_ + at};
        at += part->size() + 1;
    }
    return cookie;
}

}
