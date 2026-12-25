#pragma once

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <string_view>

namespace solar {

/// Unix seconds, UTC.
using Time = int64_t;

/// In seconds.
inline constexpr int kHourSeconds = 3600;
inline constexpr int kDaySeconds = 24 * kHourSeconds;

/// Millionths of a kW or a kWh, the PVS's own resolution.
using Micro = int64_t;
inline constexpr Micro kOne = 1'000'000;

/// Serial numbers known at once: 48 on the roof plus replaced ones.
inline constexpr int kMaxPanels = 64;
inline constexpr size_t kSerialBytes = 24;
inline constexpr size_t kModelBytes = 24;
inline constexpr size_t kHostBytes = 64;

/// Text of at most N - 1 bytes, kept in place.
template <size_t N>
class Text {
   public:
    Text() = default;
    explicit Text(std::string_view text) { assign(text); }

    /// Keeps what fits; false if some was cut off.
    bool assign(std::string_view text) {
        const size_t length = text.copy(text_, N - 1);
        std::memset(text_ + length, 0, N - length);
        return length == text.size();
    }
    /// Adds what fits; false if some was cut off.
    bool append(std::string_view text) {
        const size_t used = view().size();
        const size_t length = text.copy(text_ + used, N - 1 - used);
        return length == text.size();
    }
    std::string_view view() const { return text_; }
    const char* c_str() const { return text_; }
    bool empty() const { return text_[0] == '\0'; }
    friend bool operator==(const Text& a, const Text& b) { return a.view() == b.view(); }
    friend bool operator!=(const Text& a, const Text& b) { return !(a == b); }

   private:
    char text_[N] = {};
};

using Serial = Text<kSerialBytes>;
using Model = Text<kModelBytes>;
/// "192.168.1.50", "192.168.1.50:8443" or "pvs.local".
using Host = Text<kHostBytes>;

/// The one lock between the PVS task, which changes the history, and the web task, which reads it.
/// The PVS side holds it only while it stores something, never while it waits for the network.
class Lock {
   public:
    virtual void take() = 0;
    virtual void give() = 0;

   protected:
    ~Lock() = default;
};

class Guard {
   public:
    explicit Guard(Lock& lock) : lock_(lock) { lock_.take(); }
    ~Guard() { lock_.give(); }
    Guard(const Guard&) = delete;
    Guard& operator=(const Guard&) = delete;

   private:
    Lock& lock_;
};

}
