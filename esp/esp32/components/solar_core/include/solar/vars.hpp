#pragma once

#include <string_view>

#include "solar/json_reader.hpp"
#include "solar/types.hpp"

namespace solar {

class VarSink {
   public:
    /// A number or a word comes as its JSON text, null as "". Both views end with the call.
    virtual void on_var(std::string_view name, std::string_view value) = 0;

   protected:
    ~VarSink() = default;
};

/// Takes a /vars reply apart as it arrives, in pieces cut anywhere. The PVS sends two shapes:
/// {"<name>": "<value>", ...}, where only names starting with "/" count, and
/// {"values": [{"name": "...", "value": "..."}, ...], "count": n}.
/// A variable with a name or value longer than kFieldBytes is left out, never cut short.
class VarsParser final : public JsonSink {
   public:
    static constexpr size_t kFieldBytes = 96;

    explicit VarsParser(VarSink& sink) : sink_(sink) {}

    /// False once the reply can't be JSON of either shape. Numbers are not checked.
    bool feed(std::string_view piece) { return reader_.feed(piece); }
    /// True if a whole reply arrived.
    bool finish() const { return reader_.done(); }
    int found() const { return found_; }

   private:
    using Field = Text<kFieldBytes + 1>;

    bool on_value(std::string_view path, const JsonValue& value) override;
    bool on_end(std::string_view path) override;
    void emit(std::string_view name, std::string_view value);

    VarSink& sink_;
    int found_ = 0;
    bool too_long_ = false;
    Field name_;
    Field item_;
    char value_[kFieldBytes];
    JsonReader reader_{*this, value_, sizeof value_};
};

}
