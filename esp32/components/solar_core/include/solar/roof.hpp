#pragma once

#include <cstddef>
#include <cstdint>
#include <string_view>

namespace solar {

/// Of the JSON that POST /api/roof takes, which is kept as it came.
inline constexpr size_t kMaxRoofBytes = 8192;

/// kNone is {"layout": null}.
enum class Roof : uint8_t { kInvalid, kNone, kLayout };

/// Accepts exactly the layouts that solar_monitor/roof.py does. Numbers are compared as they are written, digit by
/// digit, and an exponent can have 9 digits.
Roof check_roof(std::string_view text);

/// Where the roof drawing is kept.
class RoofStore {
   public:
    /// Empty when there is none. Valid until the next request is read.
    virtual std::string_view load() = 0;
    /// Removes it when `text` is empty, and writes nothing when that is what is there already. False if it failed.
    virtual bool save(std::string_view text) = 0;

   protected:
    ~RoofStore() = default;
};

}
