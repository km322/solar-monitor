#include "solar/json_reader.hpp"

#include "text.hpp"

namespace solar {
namespace {

bool is_space(char c) { return c == ' ' || c == '\t' || c == '\n' || c == '\r'; }

}

bool JsonReader::feed(std::string_view piece) {
    for (char c : piece) {
        if (!take(c)) state_ = State::kFailed;
        if (state_ == State::kFailed || state_ == State::kStopped) return false;
    }
    return true;
}

bool JsonReader::take(char c) {
    switch (state_) {
        case State::kString:
            if (c != '\\') end_half_pair();
            if (c == '"') {
                if (in_key_) {
                    state_ = State::kColon;
                } else {
                    end_value(JsonValue::Kind::kText);
                }
                return true;
            }
            if (c == '\\') {
                state_ = State::kEscape;
                return true;
            }
            put(c);
            return static_cast<unsigned char>(c) >= ' ';
        case State::kEscape: return take_escaped(c);
        case State::kUnicode: return take_unicode(c);
        case State::kScalar: return take_scalar(c);
        default: break;
    }
    if (is_space(c)) return true;
    switch (state_) {
        case State::kFirstItem: return c == ']' ? close(c) : begin_value(c);
        case State::kValue: return begin_value(c);
        case State::kFirstKey: return c == '}' ? close(c) : begin_key(c);
        case State::kKey: return begin_key(c);
        case State::kColon: state_ = State::kValue; return c == ':';
        case State::kSeparator: return take_separator(c);
        default: return false;
    }
}

bool JsonReader::take_escaped(char c) {
    if (c == 'u') {
        state_ = State::kUnicode;
        hex_digits_ = 0;
        unicode_ = 0;
        return true;
    }
    const std::optional<char> meaning = unescaped(c);
    if (!meaning) return false;
    end_half_pair();
    put(*meaning);
    state_ = State::kString;
    return true;
}

bool JsonReader::take_unicode(char c) {
    const int digit = hex_digit(c);
    if (digit < 0) return false;
    unicode_ = static_cast<uint16_t>(unicode_ << 4 | digit);
    if (++hex_digits_ < 4) return true;
    state_ = State::kString;
    const bool low = unicode_ >= 0xDC00 && unicode_ < 0xE000;
    if (low && high_surrogate_) {
        put_code(0x10000 + ((high_surrogate_ - 0xD800u) << 10) + (unicode_ - 0xDC00u));
        high_surrogate_ = 0;
        return true;
    }
    end_half_pair();
    if (unicode_ >= 0xD800 && unicode_ < 0xDC00) {
        high_surrogate_ = unicode_;
    } else {
        put_code(low ? 0xFFFD : unicode_);
    }
    return true;
}

void JsonReader::end_half_pair() {
    if (high_surrogate_) put_code(0xFFFD);
    high_surrogate_ = 0;
}

bool JsonReader::take_scalar(char c) {
    constexpr std::string_view kNumberCharacters = "0123456789+-.eE";
    const bool more = literal_ ? *literal_ != '\0' : kNumberCharacters.find(c) != kNumberCharacters.npos;
    if (more) {
        put(c);
        return !literal_ || *literal_++ == c;
    }
    end_value(value_[0] == 'n' ? JsonValue::Kind::kNull : JsonValue::Kind::kPlain);
    return state_ == State::kStopped || is_space(c) || take_separator(c);
}

bool JsonReader::take_separator(char c) {
    if (c != ',') return close(c);
    state_ = in_list() ? State::kValue : State::kKey;
    return true;
}

bool JsonReader::begin_key(char c) {
    state_ = State::kString;
    in_key_ = true;
    path_bytes_ = path_ends_[depth_];
    if (path_bytes_ > 0) put_path('.');
    return c == '"';
}

bool JsonReader::begin_value(char c) {
    if (depth_ > 0 && in_list()) {
        path_bytes_ = path_ends_[depth_];
        put_path('[');
        put_path(']');
    }
    if (c == '{' || c == '[') return open(c);
    if (depth_ == 0) return false;
    value_bytes_ = 0;
    in_key_ = false;
    if (c == '"') {
        state_ = State::kString;
        return true;
    }
    literal_ = c == 't' ? "rue" : c == 'f' ? "alse" : c == 'n' ? "ull" : nullptr;
    state_ = State::kScalar;
    put(c);
    return literal_ || c == '-' || (c >= '0' && c <= '9');
}

bool JsonReader::open(char c) {
    const bool object = c == '{';
    if (depth_ == kMaxDepth || (depth_ == 0 && !object)) return false;
    path_ends_[++depth_] = path_bytes_;
    objects_ = objects_ << 1 | object;
    state_ = object ? State::kFirstKey : State::kFirstItem;
    return true;
}

bool JsonReader::close(char c) {
    if (c != (in_list() ? ']' : '}')) return false;
    path_bytes_ = path_ends_[depth_];
    --depth_;
    objects_ >>= 1;
    state_ = depth_ == 0 ? State::kDone : State::kSeparator;
    if (path_bytes_ <= kPathBytes && !sink_.on_end({path_, path_bytes_})) state_ = State::kStopped;
    return true;
}

void JsonReader::end_value(JsonValue::Kind kind) {
    state_ = State::kSeparator;
    if (path_bytes_ > kPathBytes) return;
    JsonValue value{JsonValue::Kind::kTooLong, {}};
    if (value_bytes_ <= room_) value = {kind, {value_, value_bytes_}};
    if (!sink_.on_value({path_, path_bytes_}, value)) state_ = State::kStopped;
}

void JsonReader::put(char c) {
    if (in_key_) return put_path(c);
    if (value_bytes_ < room_) value_[value_bytes_] = c;
    ++value_bytes_;
}

void JsonReader::put_path(char c) {
    if (path_bytes_ < kPathBytes) path_[path_bytes_] = c;
    if (path_bytes_ <= kPathBytes) ++path_bytes_;
}

void JsonReader::put_code(uint32_t code) {
    const auto put_tail = [&](int shift) { put(static_cast<char>(0x80 | (code >> shift & 0x3F))); };
    if (code < 0x80) {
        put(static_cast<char>(code));
        return;
    }
    if (code < 0x800) {
        put(static_cast<char>(0xC0 | code >> 6));
    } else if (code < 0x10000) {
        put(static_cast<char>(0xE0 | code >> 12));
        put_tail(6);
    } else {
        put(static_cast<char>(0xF0 | code >> 18));
        put_tail(12);
        put_tail(6);
    }
    put_tail(0);
}

}
