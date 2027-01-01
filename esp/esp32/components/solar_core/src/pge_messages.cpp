#include "pge_messages.hpp"

#include <algorithm>
#include <iterator>

#include "solar/number.hpp"
#include "solar/pvs.hpp"
#include "text.hpp"

namespace solar {
namespace {

constexpr std::string_view kTokenStart = "let tokenFromApex = '";
constexpr Micro kMaxKwh = 1'000'000 * kOne;

bool is_text(const JsonValue& value) { return value.kind == JsonValue::Kind::kText; }

/// Fit for an address and a header.
bool is_id(const JsonValue& value) {
    return is_text(value) && !value.text.empty() &&
           std::all_of(value.text.begin(), value.text.end(), [](char c) { return is_letter_or_digit(c) || c == '-'; });
}

/// Nothing for a time that doesn't say how far it is from UTC.
std::optional<Time> parse_time(std::string_view text) {
    constexpr size_t kDateAndHour = 13;
    if (text.find_first_of("Z+-", kDateAndHour) == text.npos) return std::nullopt;
    return parse_measured(text);
}

/// The list that PG&E sends as JSON inside of a text, put into an object.
class NumberList final : public JsonSink {
   public:
    NumberList(Text<24>* numbers, int room) : numbers_(numbers), room_(room) {}
    bool on_value(std::string_view path, const JsonValue& value) override {
        if (path != "list[].value") return true;
        if (!is_text(value)) return false;
        const Text<24> number(value.text);
        if (count < room_ && std::find(numbers_, numbers_ + count, number) == numbers_ + count) {
            numbers_[count++] = number;
        }
        return true;
    }
    bool on_end(std::string_view) override { return true; }
    int count = 0;

   private:
    Text<24>* const numbers_;
    const int room_;
};

}

void PgeDraft::put(std::string_view text) {
    if (used_ + text.size() <= room_) text.copy(text_ + used_, text.size());
    used_ += text.size();
}

void PgeDraft::put_field(std::string_view name, std::string_view value) {
    put("&");
    put(name);
    put("=");
    put_encoded(value);
}

bool PgeDraft::write(std::string_view piece) {
    in_form ? put_encoded(piece) : put(piece);
    return fits();
}

void PgeDraft::put_encoded(std::string_view text) {
    constexpr char kHex[] = "0123456789ABCDEF";
    constexpr std::string_view kPlain = "_.-~";
    for (const char& c : text) {
        const auto byte = static_cast<unsigned char>(c);
        const char escaped[] = {'%', kHex[byte >> 4], kHex[byte & 15]};
        if (c == ' ') {
            put("+");
        } else if (is_letter_or_digit(c) || kPlain.find(c) != kPlain.npos) {
            put({&c, 1});
        } else {
            put({escaped, sizeof escaped});
        }
    }
}

bool TokenPage::on_body(std::string_view piece) {
    for (const char& c : piece) {
        if (matched_ < kTokenStart.size()) {
            matched_ = c == kTokenStart[matched_] ? matched_ + 1 : c == kTokenStart[0];
            continue;
        }
        complete_ = c == '\'';
        if (complete_ || c <= ' ' || c > '~' || !token_.append({&c, 1})) return false;
    }
    return true;
}

bool ApexReply::on_value(std::string_view path, const JsonValue& value) {
    constexpr std::string_view kReturned = "actions[].returnValue.returnValue.";
    if (path == "actions[].state") succeeded_ = value.text == "SUCCESS";
    if (starts_with(path, kReturned)) overflowed_ |= !on_returned(path.substr(kReturned.size()), value);
    return !overflowed_;
}

bool ApexReply::on_end(std::string_view path) {
    arrived_ |= path == "actions[]";
    return !arrived_;
}

bool ApexTexts::on_returned(std::string_view name, const JsonValue& value) {
    const Kept* const end = kept_ + count_;
    const Kept* const kept = std::find_if(std::cbegin(kept_), end, [&](const Kept& one) { return one.name == name; });
    if (kept == end || value.kind == JsonValue::Kind::kNull) return true;
    const bool is_whole = value.kind != JsonValue::Kind::kTooLong && kept->assign(kept->text, value.text);
    return is_whole || kept->length == Length::kMayBeCut;
}

bool BillingReply::on_returned(std::string_view name, const JsonValue& value) {
    if (name != "userAccounts") return true;
    char number[sizeof *numbers_];
    NumberList list(numbers_, room_);
    JsonReader reader(list, number, sizeof number);
    const bool good = reader.feed(R"({"list":)") && reader.feed(value.text) && reader.feed("}") && reader.done();
    count_ = good ? list.count : 0;
    return value.kind != JsonValue::Kind::kTooLong;
}

bool CustomersReply::on_value(std::string_view path, const JsonValue& value) {
    constexpr std::string_view kAccount = "customers[].utilityAccounts[].";
    if (path == "customers[].uuid") good_ &= is_id(value) && customer_.assign(value.text);
    if (!starts_with(path, kAccount)) return good_;
    const std::string_view name = path.substr(kAccount.size());
    if (name == "uuid" && !(is_id(value) && account_.uuid.assign(value.text))) account_.uuid = {};
    if (name == "preferredUtilityAccountId" && !(is_text(value) && account_.number.assign(value.text))) {
        account_.number = {};
    }
    if (name == "meterType") is_electric_ = value.text == "ELEC";
    if (name == "readResolution") {
        account_.readings = value.text == "DAY"       ? PgeAccount::Readings::kDaily
                            : value.text == "BILLING" ? PgeAccount::Readings::kMonthly
                                                      : PgeAccount::Readings::kHourly;
    }
    return good_;
}

bool CustomersReply::on_end(std::string_view path) {
    if (path == "customers[].utilityAccounts[]") end_account();
    if (path == "customers[]") end_customer();
    has_accounts_ |= path == "customers[].utilityAccounts";
    complete_ |= path == "customers";
    return good_ && !complete_;
}

void CustomersReply::end_account() {
    good_ &= !is_electric_ || (!account_.uuid.empty() && !account_.number.empty());
    if (good_ && is_electric_ && accounts_.count < PgeAccounts::kMax) {
        account_.billing = billing_;
        accounts_.list[accounts_.count++] = account_;
    }
    account_ = {};
    is_electric_ = false;
}

void CustomersReply::end_customer() {
    good_ &= has_accounts_ && !customer_.empty();
    any_customer_ = true;
    PgeAccount* const added = accounts_.list + first_;
    const bool is_known = std::any_of(accounts_.list, added,
                                      [&](const PgeAccount& account) { return account.customer == customer_; });
    if (is_known) accounts_.count = first_;
    for (; first_ < accounts_.count; ++first_) accounts_.list[first_].customer = customer_;
    customer_ = {};
    has_accounts_ = false;
}

bool ReadsReply::on_value(std::string_view path, const JsonValue& value) {
    constexpr std::string_view kRead = "reads[].";
    if (!starts_with(path, kRead)) return true;
    const std::string_view name = path.substr(kRead.size());
    if (name == "startTime") read_.start = parse_time(value.text);
    if (name == "endTime") read_.end = parse_time(value.text);
    if (name == "imported") read_.imported = take_kwh(value);
    if (name == "exported") read_.exported = take_kwh(value);
    if (name == "providedCost") read_.has_cost = parse_micro(value.text).value_or(0) != 0;
    if (name == "value" || (name == "consumption.value" && !read_.has_value)) {
        read_.has_value |= name == "value";
        read_.has_net = true;
        read_.net = take_kwh(value);
    }
    return good_;
}

bool ReadsReply::on_end(std::string_view path) {
    complete_ |= path == "reads";
    if (path != "reads[]") return !complete_;
    good_ &= read_.has_net && read_.start && read_.end && *read_.start < *read_.end;
    if (good_) {
        const bool has_kwh = read_.net.value_or(0) || read_.imported.value_or(0) || read_.exported.value_or(0);
        reads_.add({*read_.start, *read_.end, read_.net, has_kwh || read_.has_cost, read_.imported && read_.exported});
    }
    read_ = {};
    return good_;
}

std::optional<Micro> ReadsReply::take_kwh(const JsonValue& value) {
    if (value.kind == JsonValue::Kind::kNull) return std::nullopt;
    const std::optional<Micro> kwh = parse_micro(value.text);
    good_ &= kwh && *kwh < kMaxKwh && *kwh > -kMaxKwh;
    return kwh;
}

bool MeterReply::on_value(std::string_view path, const JsonValue& value) {
    if (ends_with(path, "].node.utilityId")) is_account_ = value.text == account_.number.view();
    if (ends_with(path, "].node.uuid") && !(is_id(value) && point_.assign(value.text))) point_ = {};
    if (ends_with(path, "registers[].serviceQuantityIdentifier")) {
        has_bought_ |= value.text == "DELIVERED";
        has_sold_ |= value.text == "RECEIVED";
    }
    return true;
}

bool MeterReply::on_end(std::string_view path) {
    if (!ends_with(path, "servicePointsConnection.edges[]")) return true;
    found_ = is_account_ && has_bought_ && has_sold_ && !point_.empty();
    has_bought_ = has_sold_ = false;
    return !found_;
}

bool RegistersReply::on_value(std::string_view path, const JsonValue& value) {
    good_ &= !starts_with(path, "errors");
    if (ends_with(path, "reads[].timeInterval")) {
        std::string_view interval = value.text;
        start_ = parse_time(take_part(interval, '/'));
        end_ = parse_time(interval);
    }
    if (ends_with(path, "reads[].measuredAmount.value")) kwh_ = parse_micro(value.text);
    return good_;
}

bool RegistersReply::on_end(std::string_view path) {
    good_ &= !starts_with(path, "errors");
    if (!ends_with(path, "reads[]")) return good_;
    const bool is_sold = path.find(".energyReceived") != path.npos;
    if (start_ && end_) reads_.add_register(*start_, *end_, is_sold, kwh_);
    start_ = end_ = std::nullopt;
    kwh_.reset();
    return good_;
}

}
