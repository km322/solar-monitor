#pragma once

#include <optional>
#include <string_view>

#include "solar/internet.hpp"
#include "solar/json.hpp"
#include "solar/json_reader.hpp"
#include "solar/pge_client.hpp"
#include "solar/pge_reads.hpp"

/// What PgeClient sends and reads, in the shapes that opower 0.25.1 has for PG&E; see solar/pge_client.hpp.
namespace solar {

inline bool ends_with(std::string_view text, std::string_view end) {
    return text.size() >= end.size() && text.substr(text.size() - end.size()) == end;
}

/// Puts a request's headers and body together.
class PgeDraft final : public Sink {
   public:
    PgeDraft(char* text, size_t room) : text_(text), room_(room) {}

    void put(std::string_view text);
    void put_field(std::string_view name, std::string_view value);
    /// What follows is the body.
    void end_headers() { headers_ = used_; }
    /// While `in_form`, this is part of a form field's value.
    bool write(std::string_view piece) override;
    bool in_form = false;

    bool fits() const { return used_ <= room_; }
    std::string_view headers() const { return {text_, headers_}; }
    std::string_view body() const { return {text_ + headers_, used_ - headers_}; }

   private:
    void put_encoded(std::string_view text);

    char* const text_;
    const size_t room_;
    size_t used_ = 0;
    size_t headers_ = 0;
};

/// A reply that is JSON. Each of its values may have `room` bytes, which are kept in `value`.
class JsonBody final : public BodySink {
   public:
    JsonBody(JsonSink& sink, char* value, size_t room) : reader_(sink, value, room) {}
    bool on_body(std::string_view piece) override { return reader_.feed(piece); }
    /// All of it came, or as much as the sink wanted.
    bool is_good() const { return reader_.done() || reader_.stopped(); }

   private:
    JsonReader reader_;
};

/// The page that has the token for Opower in its script.
class TokenPage final : public BodySink {
   public:
    explicit TokenPage(Text<2048>& token) : token_(token) { token = {}; }
    bool on_body(std::string_view piece) override;
    bool is_good() const { return complete_ && !token_.empty(); }

   private:
    Text<2048>& token_;
    size_t matched_ = 0;
    bool complete_ = false;
};

/// What an Apex action returned. Only the first action of a reply counts.
class ApexReply : public JsonSink {
   public:
    bool on_value(std::string_view path, const JsonValue& value) final;
    bool on_end(std::string_view path) final;

    bool arrived() const { return arrived_; }
    bool succeeded() const { return succeeded_; }
    /// Something that is needed was too long.
    bool overflowed() const { return overflowed_; }

   protected:
    /// False if it is too long.
    virtual bool on_returned(std::string_view, const JsonValue&) { return true; }
    ~ApexReply() = default;

   private:
    bool arrived_ = false;
    bool succeeded_ = false;
    bool overflowed_ = false;
};

/// Keeps some of the texts that an action returned.
class ApexTexts final : public ApexReply {
   public:
    enum class Length : uint8_t { kWhole, kMayBeCut };

    template <size_t N>
    void keep(std::string_view name, Text<N>& text, Length length = Length::kWhole) {
        text = {};
        const auto assign = [](void* to, std::string_view from) { return static_cast<Text<N>*>(to)->assign(from); };
        kept_[count_++] = {name, &text, assign, length};
    }

   private:
    struct Kept {
        std::string_view name;
        void* text;
        bool (*assign)(void* text, std::string_view from);
        Length length;
    };
    bool on_returned(std::string_view name, const JsonValue& value) override;

    Kept kept_[5];
    int count_ = 0;
};

/// The numbers in PG&E's account picker, each once.
class BillingReply final : public ApexReply {
   public:
    BillingReply(Text<24>* numbers, int room) : numbers_(numbers), room_(room) {}
    int count() const { return count_; }

   private:
    bool on_returned(std::string_view name, const JsonValue& value) override;

    Text<24>* const numbers_;
    const int room_;
    int count_ = 0;
};

/// The electric accounts of one reply of Opower. A customer that another reply had too is left out.
class CustomersReply final : public JsonSink {
   public:
    CustomersReply(PgeAccounts& accounts, int billing)
        : accounts_(accounts), billing_(billing), first_(accounts.count) {}
    bool on_value(std::string_view path, const JsonValue& value) override;
    bool on_end(std::string_view path) override;
    bool is_good() const { return good_ && complete_; }
    bool any_customer() const { return any_customer_; }

   private:
    void end_account();
    void end_customer();

    PgeAccounts& accounts_;
    const int billing_;
    int first_;
    Text<40> customer_;
    PgeAccount account_;
    bool is_electric_ = false;
    bool has_accounts_ = false;
    bool any_customer_ = false;
    bool complete_ = false;
    bool good_ = true;
};

/// Opower's readings, with their cost or without.
class ReadsReply final : public JsonSink {
   public:
    explicit ReadsReply(PgeReads& reads) : reads_(reads) {}
    bool on_value(std::string_view path, const JsonValue& value) override;
    bool on_end(std::string_view path) override;
    bool is_good() const { return good_ && complete_; }

   private:
    struct Read {
        std::optional<Time> start, end;
        std::optional<Micro> net, imported, exported;
        bool has_net = false;
        bool has_value = false;
        bool has_cost = false;
    };
    std::optional<Micro> take_kwh(const JsonValue& value);

    PgeReads& reads_;
    Read read_;
    bool complete_ = false;
    bool good_ = true;
};

/// Finds the service point whose meter counts each direction in a register of its own.
class MeterReply final : public JsonSink {
   public:
    explicit MeterReply(const PgeAccount& account) : account_(account) {}
    bool on_value(std::string_view path, const JsonValue& value) override;
    bool on_end(std::string_view path) override;
    bool found() const { return found_; }
    std::string_view point() const { return point_.view(); }

   private:
    const PgeAccount& account_;
    Text<40> point_;
    bool is_account_ = false;
    bool has_bought_ = false;
    bool has_sold_ = false;
    bool found_ = false;
};

/// What those registers counted.
class RegistersReply final : public JsonSink {
   public:
    explicit RegistersReply(PgeReads& reads) : reads_(reads) {}
    bool on_value(std::string_view path, const JsonValue& value) override;
    bool on_end(std::string_view path) override;
    bool is_good() const { return good_; }

   private:
    PgeReads& reads_;
    std::optional<Time> start_, end_;
    std::optional<Micro> kwh_;
    bool good_ = true;
};

}
