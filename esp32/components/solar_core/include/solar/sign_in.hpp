#pragma once

#include <string_view>

#include "solar/json.hpp"
#include "solar/types.hpp"

namespace solar {

using Digest = uint8_t[32];

class Sha256 {
   public:
    void add(const void* bytes, size_t length);
    void add(std::string_view text) { add(text.data(), text.size()); }
    void finish(Digest& digest);

   private:
    void block(const uint8_t* bytes);

    uint32_t state_[8] = {0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19};
    uint64_t length_ = 0;
    uint8_t buffer_[64];
};

void hmac_sha256(const Digest& key, std::string_view message, Digest& digest);

inline constexpr int kRememberSeconds = 7 * kDaySeconds;
inline constexpr int kSessionSeconds = 12 * kHourSeconds;
inline constexpr char kClearCookie[] = "solar_session=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0";

using CookieText = Text<160>;

/// Checks the username (any case, surrounding spaces ignored) and password, and signs cookies.
class Sessions {
   public:
    /// Off while the username is empty. `secret` is 32 random bytes kept with the settings.
    void begin(std::string_view username, std::string_view password, const Digest& secret);
    bool on() const { return on_; }

    /// Takes the same time whichever of the two is wrong.
    bool credentials_match(std::string_view username, std::string_view password) const;
    /// For Set-Cookie.
    CookieText cookie(bool remember, Time now) const;
    /// True while sign-in is off. A cookie that ends later than any made now is refused: while the clock is not
    /// set, that is every one made before.
    bool signed_in(std::string_view cookie_header, Time now) const;

   private:
    bool valid(std::string_view token, Time now) const;

    bool on_ = false;
    Digest username_ = {};
    Digest password_ = {};
    Digest key_ = {};
};

/// Refuses an address for 15 minutes after 5 wrong tries in a row. Remembers 32 addresses; when more come,
/// the one whose last wrong try is oldest is forgotten.
class Throttle {
   public:
    static constexpr int kMaxFailures = 5;
    static constexpr uint64_t kLockoutMs = 15 * 60 * 1000;

    int wait_seconds(std::string_view address, uint64_t uptime_ms);
    void failed(std::string_view address, uint64_t uptime_ms);
    void succeeded(std::string_view address);

   private:
    struct Entry {
        Text<46> address;
        uint8_t failures = 0;
        uint64_t last_ms = 0;
    };
    Entry* find(std::string_view address);

    Entry entries_[32];
};

/// "Too many wrong tries. Try again in 15 minutes."
Text<80> wait_message(int seconds);

void write_signin_page(Out& out, std::string_view error, std::string_view username, bool remember);

}
