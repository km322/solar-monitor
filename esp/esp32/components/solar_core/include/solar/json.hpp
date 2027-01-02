#pragma once

#include <optional>
#include <string_view>

#include "solar/types.hpp"

namespace solar {

/// Takes a text piece by piece.
class Sink {
   public:
    /// False when the reader is gone: no more pieces are needed.
    virtual bool write(std::string_view piece) = 0;

   protected:
    ~Sink() = default;
};

/// Gathers text into pieces of 1 KB. It is as big itself, so a task's stack has room for one only.
class Out {
   public:
    static constexpr size_t kPieceBytes = 1024;

    explicit Out(Sink& sink) : sink_(sink) {}
    Out(const Out&) = delete;
    Out& operator=(const Out&) = delete;

    void put(char c);
    void put(std::string_view text);
    /// Escapes & < > " '
    void put_html(std::string_view text);
    /// Sends what is left; false if any piece failed.
    bool finish();
    bool failed() const { return failed_; }

   private:
    Sink& sink_;
    size_t used_ = 0;
    bool failed_ = false;
    char buffer_[kPieceBytes];
};

/// Writes JSON byte for byte as Python's json.dumps() does, and adds the commas by itself. kCompact: without the spaces
/// after commas and colons.
class Json {
   public:
    enum class Style : uint8_t { kSpaced, kCompact };

    explicit Json(Out& out, Style style = Style::kSpaced) : out_(out), style_(style) {}

    Json& begin_object() { return open('{'); }
    Json& end_object() { return close('}'); }
    Json& begin_array() { return open('['); }
    Json& end_array() { return close(']'); }
    Json& key(std::string_view name);

    Json& null() { return put("null"); }
    Json& boolean(bool value) { return put(value ? "true" : "false"); }
    /// Without std::to_chars(), which takes 200 bytes more of the ESP32's stack.
    Json& integer(std::optional<int64_t> value);
    Json& string(std::string_view utf8);
    /// value / 10^decimals.
    Json& number(std::optional<int64_t> value, int decimals);
    /// kW or kWh.
    Json& micro(std::optional<Micro> value) { return number(value, 6); }
    /// A power in millionths of a kW, printed in watts.
    Json& watts(std::optional<Micro> value) { return number(value, 3); }

   private:
    Json& open(char bracket);
    Json& close(char bracket);
    Json& put(std::string_view value);
    void before_value();

    Out& out_;
    const Style style_;
    bool comma_ = false;
};

}
