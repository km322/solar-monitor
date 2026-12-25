#include "solar/json.hpp"

#include <cstring>

#include "solar/number.hpp"

namespace solar {

namespace {

constexpr uint32_t kReplacement = 0xFFFD;

uint32_t next_code_point(std::string_view& text) {
    const uint8_t first = static_cast<uint8_t>(text[0]);
    const size_t length = first < 0x80 ? 1 : first >> 5 == 6 ? 2 : first >> 4 == 14 ? 3 : first >> 3 == 30 ? 4 : 0;
    if (length == 0 || length > text.size()) {
        text.remove_prefix(1);
        return kReplacement;
    }
    uint32_t code = length == 1 ? first : first & (0x7F >> length);
    for (size_t i = 1; i < length; ++i) {
        const uint8_t next = static_cast<uint8_t>(text[i]);
        if (next >> 6 != 2) {
            text.remove_prefix(i);
            return kReplacement;
        }
        code = code << 6 | (next & 0x3F);
    }
    text.remove_prefix(length);
    constexpr uint32_t kSmallest[] = {0, 0, 0x80, 0x800, 0x10000};
    const bool surrogate = code >= 0xD800 && code < 0xE000;
    return code < kSmallest[length] || code > 0x10FFFF || surrogate ? kReplacement : code;
}

void put_unicode_escape(Out& out, uint32_t unit) {
    constexpr char kHex[] = "0123456789abcdef";
    const char escape[] = {'\\', 'u', kHex[unit >> 12], kHex[unit >> 8 & 15], kHex[unit >> 4 & 15], kHex[unit & 15]};
    out.put({escape, sizeof escape});
}

void put_string(Out& out, std::string_view text) {
    out.put('"');
    while (!text.empty()) {
        const uint32_t code = next_code_point(text);
        switch (code) {
            case '"': out.put("\\\""); break;
            case '\\': out.put("\\\\"); break;
            case '\b': out.put("\\b"); break;
            case '\f': out.put("\\f"); break;
            case '\n': out.put("\\n"); break;
            case '\r': out.put("\\r"); break;
            case '\t': out.put("\\t"); break;
            default:
                if (code >= ' ' && code <= '~') {
                    out.put(static_cast<char>(code));
                } else if (code < 0x10000) {
                    put_unicode_escape(out, code);
                } else {
                    put_unicode_escape(out, 0xD800 + ((code - 0x10000) >> 10));
                    put_unicode_escape(out, 0xDC00 + ((code - 0x10000) & 0x3FF));
                }
        }
    }
    out.put('"');
}

}

void Out::put(char c) { put(std::string_view(&c, 1)); }

void Out::put(std::string_view text) {
    while (!text.empty() && !failed_) {
        const size_t room = kPieceBytes - used_;
        const size_t length = text.size() < room ? text.size() : room;
        std::memcpy(buffer_ + used_, text.data(), length);
        used_ += length;
        text.remove_prefix(length);
        if (used_ == kPieceBytes) finish();
    }
}

void Out::put_html(std::string_view text) {
    for (char c : text) {
        switch (c) {
            case '&': put("&amp;"); break;
            case '<': put("&lt;"); break;
            case '>': put("&gt;"); break;
            case '"': put("&quot;"); break;
            case '\'': put("&#x27;"); break;
            default: put(c);
        }
    }
}

bool Out::finish() {
    if (used_ > 0 && !failed_) failed_ = !sink_.write({buffer_, used_});
    used_ = 0;
    return !failed_;
}

void Json::before_value() {
    if (comma_) out_.put(", ");
    comma_ = true;
}

Json& Json::begin_object() {
    before_value();
    out_.put('{');
    comma_ = false;
    return *this;
}

Json& Json::end_object() {
    out_.put('}');
    comma_ = true;
    return *this;
}

Json& Json::begin_array() {
    before_value();
    out_.put('[');
    comma_ = false;
    return *this;
}

Json& Json::end_array() {
    out_.put(']');
    comma_ = true;
    return *this;
}

Json& Json::key(std::string_view name) {
    before_value();
    put_string(out_, name);
    out_.put(": ");
    comma_ = false;
    return *this;
}

Json& Json::null() {
    before_value();
    out_.put("null");
    return *this;
}

Json& Json::boolean(bool value) {
    before_value();
    out_.put(value ? "true" : "false");
    return *this;
}

Json& Json::integer(int64_t value) {
    before_value();
    char digits[20];
    size_t start = sizeof digits;
    uint64_t rest = value < 0 ? 0 - static_cast<uint64_t>(value) : static_cast<uint64_t>(value);
    do {
        digits[--start] = static_cast<char>('0' + rest % 10);
        rest /= 10;
    } while (rest > 0);
    if (value < 0) digits[--start] = '-';
    out_.put({digits + start, sizeof digits - start});
    return *this;
}

Json& Json::integer(std::optional<int64_t> value) { return value ? integer(*value) : null(); }

Json& Json::string(std::string_view utf8) {
    before_value();
    put_string(out_, utf8);
    return *this;
}

Json& Json::micro(std::optional<Micro> value) { return value ? number(*value, 6) : null(); }

Json& Json::watts(std::optional<Micro> value) { return value ? number(*value, 3) : null(); }

Json& Json::number(int64_t value, int decimals) {
    before_value();
    out_.put(json_number(value, decimals).view());
    return *this;
}

}
