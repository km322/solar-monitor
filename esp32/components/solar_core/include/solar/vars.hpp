#pragma once

#include <string_view>

#include "solar/types.hpp"

namespace solar {

class VarSink {
   public:
    /// One variable. A value that isn't text comes as its JSON text, null as "". Both views end with the call.
    virtual void on_var(std::string_view name, std::string_view value) = 0;

   protected:
    ~VarSink() = default;
};

/// Takes a /vars reply apart as it arrives, in pieces cut anywhere. Accepts both shapes the PVS sends:
/// {"<name>": "<value>", ...}, where only names starting with "/" count, and
/// {"values": [{"name": "...", "value": "..."}, ...], "count": n}.
/// A name or value longer than kFieldBytes is skipped as a whole, never cut short.
class VarsParser {
   public:
    static constexpr size_t kFieldBytes = 96;

    explicit VarsParser(VarSink& sink) : sink_(sink) {}

    /// False once the reply can't be JSON of either shape. The digits of numbers are not checked.
    bool feed(std::string_view piece);
    /// True if a whole reply arrived.
    bool finish() const;
    int found() const { return found_; }

   private:
    enum class State : uint8_t;

    struct Field {
        char text[kFieldBytes];
        uint8_t length = 0;
        bool too_long = false;

        std::string_view view() const { return {text, length}; }
        void add(char c);
        void clear();
    };

    bool take(char c);
    bool take_escaped(char c);
    bool take_unicode(char c);
    bool take_scalar(char c);
    bool take_separator(char c);
    void begin_key();
    bool begin_value(char c);
    bool open(char c);
    bool close(char c);
    void end_value();
    void put(char c);
    void put_code(uint32_t code);
    void emit();

    VarSink& sink_;
    int found_ = 0;
    State state_{};
    uint8_t depth_ = 0;
    uint32_t objects_ = 0;
    uint8_t raw_depth_ = 0;
    bool in_key_ = false;
    uint8_t hex_digits_ = 0;
    uint16_t unicode_ = 0;
    uint16_t high_surrogate_ = 0;
    const char* literal_ = nullptr;
    Field* target_ = nullptr;
    Field key_;
    Field name_;
    Field value_;
};

}
