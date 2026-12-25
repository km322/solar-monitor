#pragma once

#include <optional>
#include <string_view>

#include "solar/types.hpp"

namespace solar {

/// "17898.560547" as millionths, further digits rounded. Takes what Python's float() does (sign, exponent,
/// spaces around); "nan", "inf" and anything else give nothing.
std::optional<Micro> parse_micro(std::string_view text);

/// a / b to the nearest whole number, halves up; b > 0.
int64_t divide_rounded(int64_t a, int64_t b);

inline constexpr size_t kNumberBytes = 32;
struct NumberText {
    char text[kNumberBytes] = {};
    uint8_t length = 0;
    std::string_view view() const { return {text, length}; }
};

/// value / 10^decimals as json.dumps() prints that float: "3.0", "-6.86", "5e-05". `decimals` is 0 to 6:
/// 6 for Micro values, 3 for the same number in watts.
NumberText json_number(int64_t value, int decimals);

/// f"{value:,.{shown}f}" with Python's rounding: "12,345.68", never "-0.00".
NumberText shown_number(Micro value, int shown);

/// value / 10^from rounded to `to` decimals, as Python's round() does with the nearest float.
int64_t python_round(int64_t value, int from, int to);

/// round(100 * part / whole), halves to even.
int percent(Micro part, Micro whole);

}
