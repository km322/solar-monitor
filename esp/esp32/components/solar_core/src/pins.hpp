#pragma once

#include <algorithm>

#include "solar/display.hpp"
#include "text.hpp"

namespace solar {

/// `text` is N different GPIO numbers with commas between them. Those after the first `needed` ones can be "-", which
/// gives kNoPin.
template <size_t N>
bool parse_pins(std::string_view text, uint8_t (&pins)[N], size_t needed = N) {
    constexpr int kLastPin = 63;
    if (std::count(text.begin(), text.end(), ',') != N - 1) return false;
    for (size_t i = 0; i < N; ++i) {
        const std::string_view typed = trimmed(take_part(text, ','));
        pins[i] = kNoPin;
        if (typed == "-" && i >= needed) continue;
        const std::optional<int> pin = parse_digits(typed);
        if (!pin || *pin > kLastPin || std::find(pins, pins + i, *pin) != pins + i) return false;
        pins[i] = static_cast<uint8_t>(*pin);
    }
    return true;
}

}
