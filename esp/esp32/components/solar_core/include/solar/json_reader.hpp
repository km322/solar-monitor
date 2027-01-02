#pragma once

#include <cstddef>
#include <cstdint>
#include <string_view>

namespace solar {

struct JsonValue {
    /// kPlain: a number, true or false. kTooLong: there was no room for it, and `text` is empty.
    enum class Kind : uint8_t { kText, kPlain, kNull, kTooLong };
    Kind kind;
    /// As JSON has it, but for a text what it stands for.
    std::string_view text;
};

/// `path` says where something is in the JSON: "count", "reads[].startTime". Views end with the call. False: no more is
/// needed.
class JsonSink {
   public:
    virtual bool on_value(std::string_view path, const JsonValue& value) = 0;
    /// An object or a list is complete. "reads[]" is one item of the list "reads".
    virtual bool on_end(std::string_view path) = 0;

   protected:
    ~JsonSink() = default;
};

/// Takes a JSON object apart as it arrives, in pieces cut anywhere. Numbers are not checked. What is at a longer path
/// than kPathBytes is left out.
class JsonReader {
   public:
    static constexpr int kMaxDepth = 32;
    static constexpr size_t kPathBytes = 192;

    /// A value may have `room` bytes, which are kept in `value`.
    JsonReader(JsonSink& sink, char* value, size_t room) : sink_(sink), value_(value), room_(room) {}

    /// False once the sink has enough, or when this can't be a JSON object.
    bool feed(std::string_view piece);
    /// The whole object has arrived.
    bool done() const { return state_ == State::kDone; }
    bool stopped() const { return state_ == State::kStopped; }
    /// How many objects and lists the current value is in.
    int depth() const { return depth_; }

   private:
    enum class State : uint8_t {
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
        kStopped,
    };

    bool take(char c);
    bool take_escaped(char c);
    bool take_unicode(char c);
    bool take_scalar(char c);
    bool take_separator(char c);
    bool begin_key(char c);
    bool begin_value(char c);
    bool open(char c);
    bool close(char c);
    void end_value(JsonValue::Kind kind);
    void put(char c);
    void put_code(uint32_t code);
    /// A first half of a pair that no second half followed becomes U+FFFD.
    void end_half_pair();
    void put_path(char c);
    bool in_list() const { return !(objects_ & 1); }

    JsonSink& sink_;
    char* const value_;
    const size_t room_;
    size_t value_bytes_ = 0;
    State state_ = State::kValue;
    bool in_key_ = false;
    uint8_t depth_ = 0;
    uint32_t objects_ = 0;
    uint8_t hex_digits_ = 0;
    uint16_t unicode_ = 0;
    uint16_t high_surrogate_ = 0;
    const char* literal_ = nullptr;
    /// Goes on counting past kPathBytes, which marks a path that is too long.
    uint16_t path_bytes_ = 0;
    uint16_t path_ends_[kMaxDepth + 1] = {};
    char path_[kPathBytes];
};

}
