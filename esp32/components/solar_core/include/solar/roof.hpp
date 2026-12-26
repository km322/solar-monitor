#pragma once

#include <cstddef>
#include <cstdint>
#include <string_view>

namespace solar {

/// The longest JSON that POST /api/roof takes. It is kept as it came.
inline constexpr size_t kMaxRoofBytes = 8192;

/// kNone is {"layout": null}.
enum class Roof : uint8_t { kInvalid, kNone, kLayout };

/// Accepts exactly what solar_monitor/roof.py does. Numbers are compared digit by digit, because the nearest float of
/// 100.00000000000000000001 is 100.
Roof check_roof(std::string_view text);

class RoofStore {
   public:
    /// Empty when there is none. Valid until the next request is read.
    virtual std::string_view load() = 0;
    /// Empty removes the drawing. The same one again is not written, which would only wear out the flash.
    virtual bool save(std::string_view text) = 0;

   protected:
    ~RoofStore() = default;
};

}
