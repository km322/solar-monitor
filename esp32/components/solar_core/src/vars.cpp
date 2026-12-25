#include "solar/vars.hpp"

#include "text.hpp"

namespace solar {
namespace {

constexpr int kMaxDepth = 32;
constexpr int kReplyDepth = 1;
constexpr int kListDepth = 2;
constexpr int kItemDepth = 3;

bool is_space(char c) { return c == ' ' || c == '\t' || c == '\n' || c == '\r'; }

}

enum class VarsParser::State : uint8_t {
    kValue,
    kFirstItem,
    kFirstKey,
    kKey,
    kColon,
    kSeparator,
    kString,
    kEscape,
    kUnicode,
    kScalar,
    kDone,
    kFailed,
};

void VarsParser::Field::add(char c) {
    if (length < sizeof text) {
        text[length++] = c;
    } else {
        too_long = true;
    }
}

void VarsParser::Field::clear() {
    length = 0;
    too_long = false;
}

bool VarsParser::feed(std::string_view piece) {
    for (char c : piece) {
        if (raw_depth_ > 0 && target_) target_->add(c);
        if (!take(c)) state_ = State::kFailed;
        if (state_ == State::kFailed) return false;
    }
    return state_ != State::kFailed;
}

bool VarsParser::finish() const { return state_ == State::kDone; }

bool VarsParser::take(char c) {
    switch (state_) {
        case State::kString:
            if (c == '"') {
                if (in_key_) {
                    state_ = State::kColon;
                } else {
                    end_value();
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
        case State::kFirstItem:
            if (c == ']') return close(c);
            return begin_value(c);
        case State::kValue: return begin_value(c);
        case State::kFirstKey:
            if (c == '}') return close(c);
            [[fallthrough]];
        case State::kKey: begin_key(); return c == '"';
        case State::kColon: state_ = State::kValue; return c == ':';
        case State::kSeparator: return take_separator(c);
        default: return false;
    }
}

bool VarsParser::take_escaped(char c) {
    constexpr std::string_view kEscapes = "\"\\/bfnrt";
    constexpr std::string_view kMeanings = "\"\\/\b\f\n\r\t";
    if (c == 'u') {
        state_ = State::kUnicode;
        hex_digits_ = 0;
        unicode_ = 0;
        return true;
    }
    const size_t index = kEscapes.find(c);
    if (index == kEscapes.npos) return false;
    put(kMeanings[index]);
    state_ = State::kString;
    return true;
}

bool VarsParser::take_unicode(char c) {
    const int digit = hex_digit(c);
    if (digit < 0) return false;
    unicode_ = static_cast<uint16_t>(unicode_ << 4 | digit);
    if (++hex_digits_ < 4) return true;
    state_ = State::kString;
    if (unicode_ >= 0xD800 && unicode_ < 0xDC00) {
        high_surrogate_ = unicode_;
        return true;
    }
    if (unicode_ < 0xDC00 || unicode_ >= 0xE000) {
        put_code(unicode_);
    } else {
        put_code(high_surrogate_ ? 0x10000 + ((high_surrogate_ - 0xD800u) << 10) + (unicode_ - 0xDC00u) : 0xFFFD);
    }
    high_surrogate_ = 0;
    return true;
}

bool VarsParser::take_scalar(char c) {
    constexpr std::string_view kNumberCharacters = "0123456789+-.eE";
    const bool more = literal_ ? *literal_ != '\0' : kNumberCharacters.find(c) != kNumberCharacters.npos;
    if (more) {
        put(c);
        return !literal_ || *literal_++ == c;
    }
    if (raw_depth_ == 0 && target_ && target_->view() == "null") target_->clear();
    end_value();
    return is_space(c) || take_separator(c);
}

bool VarsParser::take_separator(char c) {
    if (c != ',') return close(c);
    state_ = objects_ & 1 ? State::kKey : State::kValue;
    return true;
}

void VarsParser::begin_key() {
    state_ = State::kString;
    in_key_ = true;
    if (raw_depth_ > 0) return;
    target_ = depth_ == kReplyDepth ? &name_ : &key_;
    target_->clear();
}

bool VarsParser::begin_value(char c) {
    if (raw_depth_ == 0) {
        target_ = nullptr;
        if (depth_ == kReplyDepth && name_.view().substr(0, 1) == "/") target_ = &value_;
        if (depth_ == kItemDepth && key_.view() == "name") target_ = &name_;
        if (depth_ == kItemDepth && key_.view() == "value") target_ = &value_;
        if (target_) target_->clear();
    }
    if (c == '{' || c == '[') return open(c);
    if (depth_ == 0) return false;
    if (c == '"') {
        state_ = State::kString;
        in_key_ = false;
        return true;
    }
    literal_ = c == 't' ? "rue" : c == 'f' ? "alse" : c == 'n' ? "ull" : nullptr;
    state_ = State::kScalar;
    put(c);
    return literal_ || c == '-' || (c >= '0' && c <= '9');
}

bool VarsParser::open(char c) {
    const bool object = c == '{';
    if (depth_ == kMaxDepth || (depth_ == 0 && !object)) return false;
    if (raw_depth_ == 0) {
        const bool list = depth_ == kReplyDepth && !object && name_.view() == "values";
        const bool item = depth_ == kListDepth && object;
        if (item) {
            name_.clear();
            value_.clear();
        } else if (depth_ > 0 && !list) {
            put(c);
            raw_depth_ = depth_ + 1;
        }
    }
    ++depth_;
    objects_ = objects_ << 1 | object;
    state_ = object ? State::kFirstKey : State::kFirstItem;
    return true;
}

bool VarsParser::close(char c) {
    if (c != (objects_ & 1 ? '}' : ']')) return false;
    --depth_;
    objects_ >>= 1;
    if (raw_depth_ > depth_) {
        raw_depth_ = 0;
        end_value();
        return true;
    }
    if (raw_depth_ == 0 && depth_ == kListDepth && name_.length > 0) emit();
    state_ = depth_ == 0 ? State::kDone : State::kSeparator;
    return true;
}

void VarsParser::end_value() {
    state_ = State::kSeparator;
    if (raw_depth_ == 0 && depth_ == kReplyDepth && target_) emit();
}

void VarsParser::put(char c) {
    if (raw_depth_ == 0 && target_) target_->add(c);
}

void VarsParser::put_code(uint32_t code) {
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

void VarsParser::emit() {
    if (name_.too_long || value_.too_long) return;
    ++found_;
    sink_.on_var(name_.view(), value_.view());
}

}
