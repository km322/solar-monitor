#include "solar/number.hpp"

#include <algorithm>
#include <climits>
#include <cmath>
#include <limits>

#include "text.hpp"

namespace solar {
namespace {

constexpr int64_t kPowers[] = {1, 10, 100, 1'000, 10'000, 100'000, 1'000'000};
constexpr int kKeptDigits = 18;
constexpr int kExponentLimit = 1'000;

bool is_digit(char c) { return c >= '0' && c <= '9'; }

bool take_minus(std::string_view& text) {
    if (text.empty() || (text[0] != '-' && text[0] != '+')) return false;
    const bool minus = text[0] == '-';
    text.remove_prefix(1);
    return minus;
}

uint64_t magnitude(int64_t value) { return value < 0 ? 0 - static_cast<uint64_t>(value) : value; }

int compare_float_to_decimal(int64_t value, int64_t scale) {
    int exponent = 0;
    const double fraction = std::frexp(static_cast<double>(value) / static_cast<double>(scale), &exponent);
    const auto mantissa = static_cast<uint64_t>(std::ldexp(fraction, 53));
    const int shift = 53 - exponent;
    const uint64_t exact = shift < 64 ? static_cast<uint64_t>(value) << shift : 0;
    const auto difference = static_cast<int64_t>(mantissa * static_cast<uint64_t>(scale) - exact);
    return (difference > 0) - (difference < 0);
}

class Writer {
   public:
    explicit Writer(NumberText& out) : out_(out) {}
    void put(char c) { out_.text[out_.length++] = c; }
    void put_digits(uint64_t number, int width, bool commas) {
        char digits[20];
        int count = 0;
        do {
            digits[count++] = static_cast<char>('0' + number % 10);
            number /= 10;
        } while (number > 0 || count < width);
        while (count-- > 0) {
            put(digits[count]);
            if (commas && count > 0 && count % 3 == 0) put(',');
        }
    }

   private:
    NumberText& out_;
};

}

std::optional<Micro> parse_micro(std::string_view text) {
    text = trimmed(text);
    const bool minus = take_minus(text);
    int64_t digits = 0;
    int kept = 0;
    int exponent = 6;
    bool any = false;
    bool after_point = false;
    while (!text.empty() && (is_digit(text[0]) || (text[0] == '.' && !after_point))) {
        const char c = text[0];
        text.remove_prefix(1);
        if (c == '.') {
            after_point = true;
            continue;
        }
        any = true;
        if (kept < kKeptDigits) {
            digits = digits * 10 + (c - '0');
            kept += digits > 0;
            exponent -= after_point;
        } else {
            exponent += !after_point;
        }
    }
    if (!any) return std::nullopt;
    if (!text.empty() && (text[0] == 'e' || text[0] == 'E')) {
        text.remove_prefix(1);
        const bool negative = take_minus(text);
        if (text.empty()) return std::nullopt;
        int size = 0;
        for (; !text.empty() && is_digit(text[0]); text.remove_prefix(1)) {
            if (size < kExponentLimit) size = size * 10 + (text[0] - '0');
        }
        exponent += negative ? -size : size;
    }
    if (!text.empty()) return std::nullopt;
    for (; exponent > 0 && digits > 0; --exponent) {
        if (digits > std::numeric_limits<int64_t>::max() / 10) return std::nullopt;
        digits *= 10;
    }
    for (; exponent < -1 && digits > 0; ++exponent) digits /= 10;
    if (exponent < 0) digits = divide_rounded(digits, 10);
    return minus ? -digits : digits;
}

int64_t divide_rounded(int64_t a, int64_t b) {
    int64_t quotient = a / b;
    int64_t rest = a % b;
    if (rest < 0) {
        rest += b;
        --quotient;
    }
    return quotient + (rest >= b - rest);
}

NumberText json_number(int64_t value, int decimals) {
    NumberText out;
    Writer writer(out);
    if (value < 0) writer.put('-');
    uint64_t digits = magnitude(value);
    while (decimals > 1 && digits % 10 == 0) {
        digits /= 10;
        --decimals;
    }
    const uint64_t scale = kPowers[decimals];
    if (digits > 0 && digits < scale / 10'000) {
        int exponent = decimals;
        uint64_t unit = 1;
        for (; digits / unit >= 10; unit *= 10) --exponent;
        writer.put_digits(digits / unit, 1, false);
        if (unit > 1) {
            writer.put('.');
            writer.put_digits(digits % unit, decimals - exponent, false);
        }
        writer.put('e');
        writer.put('-');
        writer.put_digits(exponent, 2, false);
        return out;
    }
    writer.put_digits(digits / scale, 1, false);
    writer.put('.');
    writer.put_digits(digits % scale, decimals, false);
    return out;
}

NumberText shown_number(Micro value, int shown) {
    const int64_t rounded = python_round(value, 6, shown);
    const uint64_t digits = magnitude(rounded);
    const uint64_t scale = kPowers[shown];
    NumberText out;
    Writer writer(out);
    if (rounded < 0) writer.put('-');
    writer.put_digits(digits / scale, 1, true);
    if (shown > 0) {
        writer.put('.');
        writer.put_digits(digits % scale, shown, false);
    }
    return out;
}

int64_t python_round(int64_t value, int from, int to) {
    const auto size = static_cast<int64_t>(magnitude(value));
    const int64_t step = kPowers[from - to];
    int64_t rounded = size / step;
    const int64_t twice_rest = 2 * (size % step);
    if (twice_rest > step) {
        ++rounded;
    } else if (twice_rest == step) {
        const int side = compare_float_to_decimal(size, kPowers[from]);
        rounded += side > 0 || (side == 0 && rounded % 2 == 1);
    }
    return value < 0 ? -rounded : rounded;
}

int percent(Micro part, Micro whole) {
    constexpr double kUnit = 1'000'000;
    const double rounded =
        std::nearbyint(100 * (static_cast<double>(part) / kUnit) / (static_cast<double>(whole) / kUnit));
    return static_cast<int>(std::clamp<double>(rounded, INT_MIN, INT_MAX));
}

}
