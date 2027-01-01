#pragma once

#include <cstddef>
#include <cstdint>
#include <string_view>

namespace solar {

/// The longest JSON that POST /api/roof takes. It is kept as it came.
inline constexpr size_t kMaxRoofBytes = 8192;

/// kNone is {"layout": null}.
enum class Roof : uint8_t { kInvalid, kNone, kLayout };

/// Serial numbers in a drawing. They point into its text, and can still have JSON escapes.
struct RoofSerials {
    static constexpr int kMax = 64;
    std::string_view texts[kMax];
    int count = 0;

    /// -1: not there.
    int find(std::string_view serial) const;
};

/// Accepts exactly what solar_monitor/roof.py does. Numbers are compared digit by digit, because the nearest float of
/// 100.00000000000000000001 is 100.
Roof check_roof(std::string_view text);

/// The serial numbers in the order of the panel numbers that somebody chose; none without a valid drawing.
RoofSerials roof_numbers(std::string_view text);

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
