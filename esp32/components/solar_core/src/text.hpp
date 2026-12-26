#pragma once

#include <algorithm>
#include <cstdint>
#include <optional>
#include <string_view>

namespace solar {

inline bool starts_with(std::string_view text, std::string_view start) {
    return text.substr(0, start.size()) == start;
}

inline char lower(char c) { return c >= 'A' && c <= 'Z' ? static_cast<char>(c | 0x20) : c; }

inline bool same_ignoring_case(std::string_view a, std::string_view b) {
    return std::equal(a.begin(), a.end(), b.begin(), b.end(), [](char x, char y) { return lower(x) == lower(y); });
}

inline bool is_letter_or_digit(char c) {
    return (c >= '0' && c <= '9') || (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z');
}

/// Without the spaces, tabs and line ends around it.
inline std::string_view trimmed(std::string_view text) {
    constexpr std::string_view kSpaces = " \t\n\v\f\r";
    const size_t first = text.find_first_not_of(kSpaces);
    if (first == text.npos) return {};
    return text.substr(first, text.find_last_not_of(kSpaces) - first + 1);
}

/// Takes the text up to the first `separator` off `text`, or all of it, and the separator too.
inline std::string_view take_part(std::string_view& text, char separator) {
    const std::string_view part = text.substr(0, text.find(separator));
    text.remove_prefix(std::min(part.size() + 1, text.size()));
    return part;
}

/// Up to 9 digits and nothing else.
inline std::optional<int> parse_digits(std::string_view text) {
    if (text.empty() || text.size() > 9) return std::nullopt;
    int value = 0;
    for (char c : text) {
        if (c < '0' || c > '9') return std::nullopt;
        value = value * 10 + (c - '0');
    }
    return value;
}

/// -1 if it isn't one.
inline int hex_digit(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    c = lower(c);
    return c >= 'a' && c <= 'f' ? c - 'a' + 10 : -1;
}

/// What a backslash and `c` stand for in JSON. Nothing for `u`, which needs the digits after it.
inline std::optional<char> unescaped(char c) {
    constexpr std::string_view kEscapes = "\"\\/bfnrt";
    constexpr std::string_view kMeanings = "\"\\/\b\f\n\r\t";
    const size_t index = kEscapes.find(c);
    if (index == kEscapes.npos) return std::nullopt;
    return kMeanings[index];
}

/// Takes the first character off UTF-8 text that is not empty, or the first wrong bytes, which give nothing.
inline std::optional<uint32_t> next_code_point(std::string_view& text) {
    const uint8_t first = static_cast<uint8_t>(text[0]);
    const size_t length = first < 0x80 ? 1 : first >> 5 == 6 ? 2 : first >> 4 == 14 ? 3 : first >> 3 == 30 ? 4 : 0;
    if (length == 0 || length > text.size()) {
        text.remove_prefix(1);
        return std::nullopt;
    }
    uint32_t code = length == 1 ? first : first & (0x7F >> length);
    for (size_t i = 1; i < length; ++i) {
        const uint8_t next = static_cast<uint8_t>(text[i]);
        if (next >> 6 != 2) {
            text.remove_prefix(i);
            return std::nullopt;
        }
        code = code << 6 | (next & 0x3F);
    }
    text.remove_prefix(length);
    constexpr uint32_t kSmallest[] = {0, 0, 0x80, 0x800, 0x10000};
    const bool surrogate = code >= 0xD800 && code < 0xE000;
    if (code < kSmallest[length] || code > 0x10FFFF || surrogate) return std::nullopt;
    return code;
}

/// "pvs.local", for example.
inline bool is_local_name(std::string_view name) {
    constexpr std::string_view kLocal = ".local";
    return name.size() > kLocal.size() && same_ignoring_case(name.substr(name.size() - kLocal.size()), kLocal);
}

}
