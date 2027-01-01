#include "solar/json.hpp"

#include <cstring>

#include "solar/number.hpp"
#include "text.hpp"

namespace solar {

namespace {

constexpr uint32_t kReplacement = 0xFFFD;

void put_unicode_escape(Out& out, uint32_t unit) {
    constexpr char kHex[] = "0123456789abcdef";
    const char escape[] = {'\\', 'u', kHex[unit >> 12], kHex[unit >> 8 & 15], kHex[unit >> 4 & 15], kHex[unit & 15]};
    out.put({escape, sizeof escape});
}

void put_string(Out& out, std::string_view text) {
    out.put('"');
    while (!text.empty()) {
        const uint32_t code = next_code_point(text).value_or(kReplacement);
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
    if (comma_) out_.put(style_ == Style::kSpaced ? ", " : ",");
    comma_ = true;
}

Json& Json::open(char bracket) {
    before_value();
    out_.put(bracket);
    comma_ = false;
    return *this;
}

Json& Json::close(char bracket) {
    out_.put(bracket);
    comma_ = true;
    return *this;
}

Json& Json::put(std::string_view value) {
    before_value();
    out_.put(value);
    return *this;
}

Json& Json::key(std::string_view name) {
    before_value();
    put_string(out_, name);
    out_.put(style_ == Style::kSpaced ? ": " : ":");
    comma_ = false;
    return *this;
}

/// Without std::to_chars(), which takes 200 bytes more of the ESP32's stack.
Json& Json::integer(std::optional<int64_t> value) {
    if (!value) return null();
    char digits[20];
    size_t start = sizeof digits;
    uint64_t rest = *value < 0 ? 0 - static_cast<uint64_t>(*value) : static_cast<uint64_t>(*value);
    do {
        digits[--start] = static_cast<char>('0' + rest % 10);
        rest /= 10;
    } while (rest > 0);
    if (*value < 0) digits[--start] = '-';
    return put({digits + start, sizeof digits - start});
}

Json& Json::string(std::string_view utf8) {
    before_value();
    put_string(out_, utf8);
    return *this;
}

Json& Json::number(std::optional<int64_t> value, int decimals) {
    return value ? put(json_number(*value, decimals).view()) : null();
}

}
