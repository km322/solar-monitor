#pragma once

#include <cstddef>
#include <optional>
#include <string_view>

#include "solar/types.hpp"

namespace solar {

/// A browser's cookies for one sign-in, by RFC 6265: a cookie goes only to the host that set it, or to the domain that it
/// names and that this host is in. For HTTPS only.
class CookieJar {
   public:
    static constexpr size_t kBytes = 4608;

    /// Takes a Set-Cookie header that came from `host` at `path`. False when there is no room for the cookie.
    bool store(std::string_view host, std::string_view path, std::string_view header, Time now);

    /// The cookies for a request, one after the other, as "name=value"; `at` starts at 0. Nothing after the last one.
    std::optional<std::string_view> next(std::string_view host, std::string_view path, size_t& at) const;

    /// The value of the first cookie whose name starts with this, or "".
    std::string_view value_of(std::string_view name_start) const;

   private:
    /// Every part of a cookie ends in a zero byte.
    struct Cookie {
        std::string_view domain, path, pair;
        bool host_only;
        std::string_view name() const { return pair.substr(0, pair.find('=')); }
    };
    Cookie read(size_t& at) const;

    size_t used_ = 0;
    char text_[kBytes];
};

}
