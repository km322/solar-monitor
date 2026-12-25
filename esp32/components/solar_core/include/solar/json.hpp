#pragma once

#include <optional>
#include <string_view>

#include "solar/types.hpp"

namespace solar {

/// Where finished pieces go: one HTTP chunk each on the board, a string in tests.
class Sink {
   public:
    /// False when the reader is gone; the rest of the answer is then skipped.
    virtual bool write(std::string_view piece) = 0;

   protected:
    ~Sink() = default;
};

/// Gathers text into pieces of up to 1 KB. Lives on the stack of the task that answers.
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

/// JSON text exactly as Python's json.dumps() writes it: ", " and ": " between parts, text outside ASCII as
/// \uXXXX, numbers as json_number() prints them. Commas are added by itself.
class Json {
   public:
    explicit Json(Out& out) : out_(out) {}

    Json& begin_object();
    Json& end_object();
    Json& begin_array();
    Json& end_array();
    Json& key(std::string_view name);

    Json& null();
    Json& boolean(bool value);
    Json& integer(int64_t value);
    Json& integer(std::optional<int64_t> value);
    Json& string(std::string_view utf8);
    /// kW or kWh; nothing is null.
    Json& micro(std::optional<Micro> value);
    /// A power in millionths of a kW, printed in watts.
    Json& watts(std::optional<Micro> value);
    Json& number(int64_t value, int decimals);

   private:
    void before_value();

    Out& out_;
    bool comma_ = false;
};

}
