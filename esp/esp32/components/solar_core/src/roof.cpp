#include "solar/roof.hpp"

#include <algorithm>
#include <optional>

#include "text.hpp"

namespace solar {
namespace {

constexpr int kMaxSections = 12;
constexpr int kMaxName = 40;
constexpr int kMaxSerial = 32;

std::optional<uint32_t> next_utf16_unit(std::string_view& text) {
    uint32_t unit = 0;
    if (text.size() < 4) return std::nullopt;
    for (int i = 0; i < 4; ++i) {
        const int digit = hex_digit(text[i]);
        if (digit < 0) return std::nullopt;
        unit = unit << 4 | static_cast<uint32_t>(digit);
    }
    text.remove_prefix(4);
    return unit;
}

std::optional<uint32_t> next_character(std::string_view& text) {
    if (static_cast<uint8_t>(text[0]) < ' ') return std::nullopt;
    if (text[0] != '\\') return next_code_point(text);
    if (text.size() < 2) return std::nullopt;
    const char escape = text[1];
    text.remove_prefix(2);
    if (escape != 'u') return unescaped(escape);
    const std::optional<uint32_t> high = next_utf16_unit(text);
    if (!high || *high < 0xD800 || *high >= 0xDC00 || !starts_with(text, "\\u")) return high;
    std::string_view after = text.substr(2);
    const std::optional<uint32_t> low = next_utf16_unit(after);
    if (!low || *low < 0xDC00 || *low >= 0xE000) return high;
    text = after;
    return 0x10000 + ((*high - 0xD800) << 10) + (*low - 0xDC00);
}

bool same_string(std::string_view a, std::string_view b) {
    while (!a.empty() && !b.empty()) {
        if (next_character(a) != next_character(b)) return false;
    }
    return a.empty() && b.empty();
}

bool is_serial(std::string_view text) {
    while (!text.empty()) {
        const uint32_t c = next_character(text).value_or(0);
        if (c != '-' && !(c < 0x80 && is_letter_or_digit(static_cast<char>(c)))) return false;
    }
    return true;
}

class RoofReader {
   public:
    /// The chosen numbers go to `numbers`, because a second list here would take 1 KB of stack.
    RoofReader(std::string_view text, RoofSerials& numbers) : rest_(text), numbers_(numbers) {}

    Roof read() {
        Roof found = Roof::kLayout;
        const bool good = object({"layout"}, [&](size_t) {
            if (!null()) return layout();
            found = Roof::kNone;
            return true;
        });
        skip_space();
        return good && rest_.empty() ? found : Roof::kInvalid;
    }

   private:
    bool layout() {
        int sections = 0;
        constexpr unsigned kOptional = 1u << 1;
        return object({"sections", "numbers"}, [&](size_t member) {
            if (member == 1) return array([this] { return serial(numbers_); });
            return array([&] { return ++sections <= kMaxSections && section(); });
        }, kOptional);
    }

    bool section() {
        return object({"name", "faces", "tilt", "panels", "x", "y", "cells"}, [this](size_t member) {
            std::string_view text;
            switch (member) {
                case 0: return string(text, kMaxName);
                case 1: return number(0, 359);
                case 2: return number(0, 60);
                case 3:
                    return string(text, kMaxName) && (same_string(text, "portrait") || same_string(text, "landscape"));
                case 4:
                case 5: return number(-100, 100);
                default: return array([this] { return cell(); });
            }
        });
    }

    bool cell() {
        return object({"sn", "row", "col"},
                      [this](size_t member) { return member == 0 ? serial(placed_) : number(0, 63, true); });
    }

    bool serial(RoofSerials& others) {
        std::string_view text;
        if (others.count == RoofSerials::kMax || !string(text, kMaxSerial) || !is_serial(text)) return false;
        if (others.find(text) >= 0) return false;
        others.texts[others.count++] = text;
        return true;
    }

    template <size_t N, typename Read>
    bool object(const std::string_view (&names)[N], Read read, unsigned optional = 0) {
        unsigned missing = (1u << N) - 1;
        if (!take('{')) return false;
        do {
            std::string_view name;
            if (!string(name, kMaxName) || !take(':')) return false;
            const auto* found =
                std::find_if(names, names + N, [&](std::string_view known) { return same_string(known, name); });
            const auto member = static_cast<size_t>(found - names);
            if (member == N || !(missing >> member & 1) || !read(member)) return false;
            missing &= ~(1u << member);
        } while (take(','));
        return !(missing & ~optional) && take('}');
    }

    template <typename Read>
    bool array(Read read_item) {
        if (!take('[')) return false;
        if (take(']')) return true;
        do {
            if (!read_item()) return false;
        } while (take(','));
        return take(']');
    }

    bool string(std::string_view& inside, int most) {
        if (!take('"')) return false;
        inside = rest_;
        for (int length = 0; !rest_.empty(); ++length) {
            if (rest_[0] == '"') {
                inside.remove_suffix(rest_.size());
                rest_.remove_prefix(1);
                return length > 0;
            }
            if (length == most || !next_character(rest_)) return false;
        }
        return false;
    }

    bool number(int lowest, int highest, bool only_half_steps = false) {
        skip_space();
        const bool negative = skip('-');
        const std::string_view whole = digits();
        if (whole.empty() || (whole.size() > 1 && whole[0] == '0')) return false;
        std::string_view fraction;
        if (skip('.') && (fraction = digits()).empty()) return false;
        int exponent = 0;
        if ((skip('e') || skip('E')) && !read_exponent(exponent)) return false;

        constexpr int kPlaces[] = {1, 10, 100, 1000};
        int units = 0;
        bool half = false;
        bool finer = false;
        int place = static_cast<int>(whole.size()) + exponent;
        for (const std::string_view part : {whole, fraction}) {
            for (const char c : part) {
                --place;
                if (place >= 0) {
                    units += (c - '0') * kPlaces[std::min(place, 3)];
                } else if (place == -1 && c == '5') {
                    half = true;
                } else if (c != '0') {
                    finer = true;
                }
            }
        }
        const int limit = negative ? -lowest : highest;
        return (units < limit || (units == limit && !half && !finer)) && !(only_half_steps && finer);
    }

    bool read_exponent(int& exponent) {
        const bool negative = skip('-');
        if (!negative) skip('+');
        const std::optional<int> value = parse_digits(digits());
        exponent = negative ? -value.value_or(0) : value.value_or(0);
        return value.has_value();
    }

    std::string_view digits() {
        const std::string_view found = rest_.substr(0, rest_.find_first_not_of("0123456789"));
        rest_.remove_prefix(found.size());
        return found;
    }

    bool null() {
        skip_space();
        constexpr std::string_view kNull = "null";
        if (!starts_with(rest_, kNull)) return false;
        rest_.remove_prefix(kNull.size());
        return true;
    }

    bool take(char c) {
        skip_space();
        return skip(c);
    }

    bool skip(char c) {
        if (rest_.empty() || rest_[0] != c) return false;
        rest_.remove_prefix(1);
        return true;
    }

    void skip_space() { rest_.remove_prefix(std::min(rest_.find_first_not_of(" \t\n\r"), rest_.size())); }

    std::string_view rest_;
    RoofSerials placed_;
    RoofSerials& numbers_;
};

}

int RoofSerials::find(std::string_view serial) const {
    for (int i = 0; i < count; ++i) {
        if (same_string(texts[i], serial)) return i;
    }
    return -1;
}

Roof check_roof(std::string_view text) {
    RoofSerials numbers;
    return RoofReader(text, numbers).read();
}

RoofSerials roof_numbers(std::string_view text) {
    RoofSerials numbers;
    if (RoofReader(text, numbers).read() != Roof::kLayout) numbers.count = 0;
    return numbers;
}

}
