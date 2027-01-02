#include "solar/pge_client.hpp"

#include <algorithm>
#include <cstdarg>
#include <cstdio>
#include <type_traits>

#include "pge_messages.hpp"
#include "text.hpp"

namespace solar {
namespace {

constexpr char kAuraUrl[] = "https://myaccount.pge.com/myaccount/s/sfsites/aura?aura.ApexAction.execute=1";
constexpr char kHomeUrl[] = "https://myaccount.pge.com/myaccount/s/";
constexpr char kTokenUrl[] = "https://myaccount.pge.com/myaccount/apex/MyAcct_VF_BillInsights_OpowerDataBrowser";
constexpr char kOpowerUrl[] = "https://pge.opower.com/ei/edge/apis/";
constexpr std::string_view kPgeDomain = ".pge.com";
constexpr std::string_view kScheme = "https://";
constexpr char kCommonHeaders[] =
    "User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/136.0.0.0 Safari/537.36\r\n"
    "Accept: */*\r\n";
constexpr char kAuraCookie[] = "__Host-ERIC_PROD";

constexpr uint32_t kRequestMs = 60'000;
constexpr int kMaxRedirects = 10;
constexpr int kHttpUnauthorized = 401;
/// Opower answers for at most 26 days of hours, and 720 hours of registers.
constexpr int kBatchDays = 26;
constexpr Time kRegisterSeconds = Time{720} * kHourSeconds;

constexpr char kFindRegisters[] =
    "query OpowerRegisters($customerUrn: ID) { billingAccountByAuthContext(singlePremise: $customerUrn) { "
    "serviceAgreementsConnection(first: 25, onlyActive: true) { edges { node { utilityId serviceType "
    "servicePointsConnection(first: 25) { edges { node { uuid "
    "registers { serviceQuantityIdentifier unitOfMeasure availableReadsTimeInterval } } } } } } } } }";
constexpr char kReadRegisters[] =
    "query OpowerRegisterReads($customerUrn: ID, $spUuid: String, $timeInterval: TimeInterval, "
    "$resolution: ReadResolution) { billingAccountByAuthContext(singlePremise: $customerUrn) { "
    "serviceAgreementsConnection(onlyActive: true) { edges { node { "
    "servicePointsConnection(matching: $spUuid) { edges { node { "
    "readStreams(timeInterval: $timeInterval, readResolution: $resolution) { "
    "energyDelivered { reads { timeInterval measuredAmount { value } } } "
    "energyReceived { reads { timeInterval measuredAmount { value } } } } } } } } } } } }";

/// PG&E's days.
const TimeZone& pge_zone() { return *TimeZone::find("America/Los_Angeles"); }

/// "2026-08-31T00:00:00-07:00".
Text<32> iso_time(Time time) {
    const LocalTime local = pge_zone().local(time);
    const int west = -pge_zone().offset(time) / kHourSeconds;
    char text[40];
    std::snprintf(text, sizeof text, "%sT%02d:%02d:%02d-%02d:00", to_iso(local.date).c_str(), local.hour, local.minute,
                  local.second, west);
    return Text<32>(text);
}

/// An account number without its spaces and dashes.
Text<24> account_key(std::string_view number) {
    Text<24> key;
    for (const char c : number) {
        const char small = lower(c);
        if (is_letter_or_digit(c)) key.append({&small, 1});
    }
    return key;
}

}

std::string_view pge_option_name(PgeOption option) { return option == PgeOption::kEmail ? "Email" : "Phone"; }

PgeClient::Result PgeClient::pull(Time from) {
    begin_step();
    signed_out_ = signed_in_again_ = false;
    Result result = sign_in_and_read(from);
    if (result == Result::kFailed && signed_out_) {
        signed_in_again_ = true;
        result = sign_in_and_read(from);
    }
    return result;
}

PgeClient::Result PgeClient::choose(PgeOption option) {
    begin_step();
    chosen_ = option;
    Text<16> message;
    ApexTexts reply;
    reply.keep("retMessage", message, ApexTexts::Length::kMayBeCut);
    const Result result = act(Page::kLogin, "MyAcct_Apex_CustomMFAController", "handleChoiceofMFA", reply, [&](Json& json) {
        json.key("username");
        login_data_.browser_cookie.empty() ? json.null() : json.string(login_data_.browser_cookie.view());
        json.key("selectedChoice").string(pge_option_name(option));
        json.key("isforgotpassword").boolean(false);
    });
    if (result != Result::kOk) return result;
    if (!same_ignoring_case(message.view(), "success")) return fail(Result::kFailed, "PG&E did not send the code");
    return Result::kOk;
}

PgeClient::Result PgeClient::submit(std::string_view code) {
    begin_step();
    PgeLoginData& fresh = signing_in().fresh;
    Text<160> message;
    ApexTexts reply;
    reply.keep("returnResponse", message, ApexTexts::Length::kMayBeCut);
    reply.keep("wrapperObj.retencrUsrname", fresh.browser_cookie);
    reply.keep("wrapperObj.encryptedKey", fresh.validation_cookie);
    const Result result = act(Page::kLogin, "MyAcct_Apex_CustomMFAController", "verifySignInCode", reply, [&](Json& json) {
        json.key("input").begin_object();
        json.key("authCode").string(code);
        json.key("password").string(login_.password);
        json.key("encToken");
        login_data_.validation_cookie.empty() ? json.null() : json.string(login_data_.validation_cookie.view());
        json.key("usernameVal");
        login_data_.browser_cookie.empty() ? json.null() : json.string(login_data_.browser_cookie.view());
        json.key("isForgotPasswordFlow").boolean(false);
        json.key("otpType");
        chosen_ ? json.string(pge_option_name(*chosen_)) : json.null();
        json.end_object();
    });
    if (result != Result::kOk) return result;
    if (!same_ignoring_case(message.view(), "success")) return fail(Result::kRejected, "%s", message.c_str());
    if (fresh.empty()) return fail(Result::kFailed, "PG&E took the code, but sent nothing to sign in with");
    login_data_ = fresh;
    return Result::kOk;
}

PgeClient::Result PgeClient::sign_in_and_read(Time from) {
    if (!std::holds_alternative<SigningIn>(phase_)) phase_.emplace<SigningIn>();
    signed_out_ = false;
    Result result = sign_in();
    if (result == Result::kOk) result = find_account();
    return result == Result::kOk ? read_hours(from) : result;
}

PgeClient::Result PgeClient::sign_in() {
    PgeLoginData& fresh = signing_in().fresh;
    Text<2048>& message = opower_token_;
    ApexTexts reply;
    reply.keep("retMessage", message);
    reply.keep("retencrUsrname", fresh.browser_cookie);
    reply.keep("encryptedTFT", fresh.validation_cookie);
    reply.keep("EmailVal", labels_[static_cast<int>(PgeOption::kEmail)], ApexTexts::Length::kMayBeCut);
    reply.keep("PhoneVal", labels_[static_cast<int>(PgeOption::kPhone)], ApexTexts::Length::kMayBeCut);
    const auto put_saved = [&](Json& json, std::string_view saved) {
        login_data_.empty() || !saved.empty() ? json.string(saved.empty() ? "null" : saved) : json.null();
    };
    const Result result = act(Page::kLogin, "MyAcct_customLoginLWCController", "login", reply, [&](Json& json) {
        json.key("username").string(login_.username);
        json.key("password").string(login_.password);
        json.key("browsercookie");
        put_saved(json, login_data_.browser_cookie.view());
        json.key("validationCookie");
        put_saved(json, login_data_.validation_cookie.view());
    });
    if (result != Result::kOk) return result;
    if (!reply.succeeded()) return fail(Result::kRejected, "PG&E's sign-in ended without success");
    if (message.view() == "verifymfa :" || message.view() == "missedyou") {
        login_data_ = fresh;
        chosen_.reset();
        return Result::kNeedsCode;
    }
    if (!starts_with(message.view(), "http")) return fail(Result::kRejected, "%.160s", message.c_str());

    if (!url_.assign(message.view()) || !split_url() || !ends_with(site(), kPgeDomain)) return unexpected();
    if (open_page(nullptr) != Result::kOk) return Result::kFailed;
    url_.assign(kHomeUrl);
    if (open_page(nullptr) != Result::kOk) return Result::kFailed;
    Text<1024>& aura_token = signing_in().aura_token;
    if (!aura_token.assign(signing_in().cookies.value_of(kAuraCookie)) || aura_token.empty()) {
        return fail(Result::kFailed, "PG&E's pages did not open after the sign-in");
    }
    constexpr const char* kPreparations[][2] = {{"MyAcct_OneTrustIntegrationController", "generateToken"},
                                                {"MyAcct_AccountCacheHandler", "copyToSessionCacheForUser"}};
    for (const auto& [classname, method] : kPreparations) {
        ApexTexts nothing;
        if (act(Page::kDashboard, classname, method, nothing, nullptr) != Result::kOk) return Result::kFailed;
    }
    return read_opower_token();
}

PgeClient::Result PgeClient::read_opower_token() {
    TokenPage body(opower_token_);
    url_.assign(kTokenUrl);
    if (open_page(&body) != Result::kOk) return Result::kFailed;
    if (!body.is_good()) {
        return fail(Result::kFailed, "PG&E's page about energy use did not open Opower");
    }
    return Result::kOk;
}

PgeClient::Result PgeClient::find_account() {
    PgeAccounts& accounts = signing_in().accounts;
    accounts = {};
    account_ = {};
    const int billing_count = list_billing_accounts();
    int open = -1;
    for (int i = 0; billing_count > 1 && i < billing_count; ++i) {
        if (login_.account.empty() && accounts.count > 0) break;
        open = open_billing_account(i) && read_accounts(i) == Answer::kOk ? i : -1;
    }
    if (!accounts.any_customer) {
        if (billing_count > 1 && read_opower_token() != Result::kOk) return Result::kFailed;
        const Answer answer = read_accounts(open);
        if (answer == Answer::kStrange) return unexpected();
        if (answer != Answer::kOk) return Result::kFailed;
        if (!accounts.any_customer) return fail(Result::kFailed, "Opower has no customer for this login");
    }
    int index = 0;
    const Result result = pick_account(index);
    if (result != Result::kOk) return result;
    const int billing = accounts.list[index].billing;
    if (billing != open) {
        if (!open_billing_account(billing)) return Result::kFailed;
        const Answer answer = read_accounts(billing);
        if (answer == Answer::kStrange) return unexpected();
        if (answer != Answer::kOk) return Result::kFailed;
    }
    account_ = accounts.list[index];
    return Result::kOk;
}

int PgeClient::list_billing_accounts() {
    BillingReply reply(signing_in().billing, kMaxBilling);
    const Result result =
        act(Page::kDashboard, "MyAcct_AccountCacheHandler", "getSessionCacheVarLWC", reply, nullptr);
    return result == Result::kOk && reply.succeeded() ? reply.count() : 0;
}

bool PgeClient::open_billing_account(int index) {
    const Text<24>& number = signing_in().billing[index];
    ApexTexts reply;
    const Result result =
        act(Page::kDashboard, "MyAcct_AccountCacheHandler", "setBillingAccountSelection", reply, [&](Json& json) {
            json.key("ccspAccountId").string(number.view());
            json.key("isContinuation").boolean(false);
        });
    if (result != Result::kOk) return false;
    if (!reply.succeeded()) fail(Result::kFailed, "PG&E did not open one of the accounts");
    return reply.succeeded() && read_opower_token() == Result::kOk;
}

PgeClient::Answer PgeClient::read_accounts(int billing) {
    PgeAccounts& accounts = signing_in().accounts;
    const int before = accounts.count;
    CustomersReply reply(accounts, billing);
    url_.assign(kOpowerUrl);
    url_.append("multi-account-v1/cws/pge/customers?offset=0&batchSize=100&addressFilter=");
    Answer answer = ask_opower(reply);
    if (answer == Answer::kOk && !reply.is_good()) answer = Answer::kStrange;
    if (answer != Answer::kOk) accounts.count = before;
    accounts.any_customer |= answer == Answer::kOk && reply.any_customer();
    return answer;
}

PgeClient::Result PgeClient::pick_account(int& index) {
    const PgeAccounts& accounts = signing_in().accounts;
    if (accounts.count == 0) {
        return fail(Result::kNothingToRead, "PG&E shows no electric account for this pge.com login.");
    }
    const Text<24> wanted = account_key(login_.account);
    int exact = 0;
    int similar = 0;
    for (int i = accounts.count - 1; i >= 0 && !wanted.empty(); --i) {
        const Text<24> number = account_key(accounts.list[i].number.view());
        const bool is_exact = number == wanted;
        if (!is_exact && (exact > 0 || !ends_with(number.view(), wanted.view()))) continue;
        ++(is_exact ? exact : similar);
        index = i;
    }
    if (!wanted.empty() && exact != 1 && (exact > 1 || similar != 1)) {
        Text<80> endings;
        for (int i = 0; i < accounts.count; ++i) {
            const std::string_view number = accounts.list[i].number.view();
            if (i > 0) endings.append(", ");
            endings.append(number.substr(number.size() - std::min<size_t>(number.size(), 4)));
        }
        return fail(Result::kNothingToRead,
                    "On PG&E, %s electric account matches the account number on the setup page (this login's end in "
                    "%s). To correct it, hold the board's BOOT button for 5 seconds.",
                    exact + similar > 0 ? "more than one" : "no", endings.c_str());
    }
    const PgeAccount& account = accounts.list[index];
    if (account.readings != PgeAccount::Readings::kHourly) {
        const std::string_view number = account.number.view();
        return fail(Result::kNothingToRead,
                    "PG&E has only %s readings for account ending %s, not hourly ones, so there is nothing to check "
                    "each hour against.",
                    account.readings == PgeAccount::Readings::kDaily ? "daily" : "monthly",
                    number.substr(number.size() - std::min<size_t>(number.size(), 4)).data());
    }
    return Result::kOk;
}

PgeClient::Result PgeClient::read_hours(Time from) {
    const TimeZone& zone = pge_zone();
    const Time now = clock_.now();
    const Date first = zone.date(from);
    const Date last = zone.date(now);
    begin_reading(now);
    Answer answer = read_list(first, last, true);
    if (answer == Answer::kOk) reads().trim();
    if (answer == Answer::kFailed || (answer == Answer::kOk && !reads().data_end())) {
        begin_reading(now);
        answer = read_list(first, last, false);
        if (answer == Answer::kFailed) return Result::kFailed;
    } else if (answer == Answer::kOk && zone.date(reads().data_end()) < last) {
        answer = read_list(zone.date(reads().data_end()), last, false, reads().data_end());
        if (answer != Answer::kOk) reads().undo_list();
        if (answer != Answer::kSignedOut) answer = Answer::kOk;
    }
    if (answer == Answer::kOk && reads().end() > reads().data_end()) answer = read_registers();
    if (answer == Answer::kSignedOut) return Result::kFailed;
    if (answer == Answer::kStrange) return unexpected();
    reads().trim();
    return Result::kOk;
}

void PgeClient::begin_reading(Time now) {
    url_.assign(kOpowerUrl);
    split_url();
    PgeDraft draft(work_, sizeof work_);
    put_cookies(draft);
    draft.end_headers();
    Text<1024>& cookies = phase_.emplace<Reading>(now).cookies;
    if (!cookies.assign(draft.headers())) cookies = {};
}

PgeClient::Answer PgeClient::read_list(Date first, Date last, bool with_cost, Time from) {
    const TimeZone& zone = pge_zone();
    reads().begin_list(from);
    Date end = add_days(last, 1);
    Date start = end;
    for (; !(end < first); end = add_days(start, -1)) {
        start = std::max(first, add_days(end, -kBatchDays));
        url_.assign(kOpowerUrl);
        url_.append(with_cost ? "DataBrowser-v1/cws/cost/utilityAccount/"
                              : "DataBrowser-v1/cws/utilities/pge/utilityAccounts/");
        url_.append(account_.uuid.view());
        url_.append(with_cost ? "?aggregateType=hour&startDate=" : "/reads?aggregateType=hour&startDate=");
        url_.append(with_cost ? iso_time(zone.midnight(start)).view() : to_iso(start).view());
        url_.append("&endDate=");
        url_.append(with_cost ? iso_time(zone.midnight(end)).view() : to_iso(end).view());
        reads().begin_batch();
        ReadsReply reply(reads());
        const Answer answer = ask_opower(reply);
        if (answer != Answer::kOk) return answer;
        if (!reply.is_good()) return Answer::kStrange;
        reads().end_batch();
        if (reads().batch_is_empty()) break;
    }
    return Answer::kOk;
}

PgeClient::Answer PgeClient::read_registers() {
    MeterReply meter(account_);
    const Answer answer = ask_opower(meter, kFindRegisters);
    if (answer == Answer::kSignedOut) return answer;
    if (answer != Answer::kOk || !meter.found()) return Answer::kOk;
    const Time end = std::min(reads().end(), reads().hours().end());
    for (Time start = std::max(reads().empty_from(), reads().hours().first()); start < end; start += kRegisterSeconds) {
        Text<64> interval(iso_time(start).view());
        interval.append("/");
        interval.append(iso_time(std::min(start + kRegisterSeconds, end)).view());
        RegistersReply reply(reads());
        const Answer window = ask_opower(reply, kReadRegisters, meter.point(), interval.view());
        if (window == Answer::kSignedOut) return window;
        reads().end_registers(window == Answer::kOk && reply.is_good());
    }
    return Answer::kOk;
}

template <class Write>
PgeClient::Result PgeClient::act(Page page, const char* classname, const char* method, ApexReply& reply,
                                 Write write) {
    url_.assign(kAuraUrl);
    split_url();
    PgeDraft draft(work_, sizeof work_);
    begin_request(draft);
    draft.put("content-type: application/x-www-form-urlencoded; charset=UTF-8\r\n");
    draft.end_headers();
    write_action(draft, page, classname, method, write);
    JsonBody body(reply, work_, sizeof work_);
    const int status = send(draft, true, &body);
    if (status == 0) return Result::kFailed;
    if (status >= 300) return fail_status(status);
    if (reply.overflowed()) return fail(Result::kFailed, "PG&E's answer is longer than this board can keep");
    if (!body.is_good()) return unexpected();
    if (!reply.arrived()) return fail(Result::kFailed, "PG&E answered without a result for %s", method);
    return Result::kOk;
}

/// Not inside act(), which would then keep the Out on the stack while it waits for the reply.
template <class Write>
__attribute__((noinline)) void PgeClient::write_action(PgeDraft& draft, Page page, const char* classname,
                                                       const char* method, Write write) const {
    const bool is_login = page == Page::kLogin;
    draft.put("message=");
    draft.in_form = true;
    Out out(draft);
    Json json(out, Json::Style::kCompact);
    json.begin_object().key("actions").begin_array().begin_object();
    json.key("descriptor").string("aura://ApexActionController/ACTION$execute");
    json.key("params").begin_object();
    json.key("classname").string(classname);
    json.key("method").string(method);
    if constexpr (!std::is_same_v<Write, std::nullptr_t>) {
        json.key("params").begin_object();
        write(json);
        json.end_object();
    }
    json.end_object().end_object().end_array().end_object();
    out.finish();
    const std::string_view token = is_login ? "null" : std::get_if<SigningIn>(&phase_)->aura_token.view();
    draft.put_field("aura.context", is_login ? R"({"app":"siteforce:loginApp2"})" : R"({"app":"siteforce:communityApp"})");
    draft.put_field("aura.pageURI", is_login ? "/myaccount/s/login/" : "/myaccount/s/");
    draft.put_field("aura.token", token);
}

PgeClient::Result PgeClient::open_page(BodySink* body) {
    for (int i = 0; i < kMaxRedirects; ++i) {
        if (!split_url()) return unexpected();
        PgeDraft draft(work_, sizeof work_);
        begin_request(draft);
        draft.end_headers();
        const int status = send(draft, false, body);
        if (status == 0) return Result::kFailed;
        if (status >= 400) return fail_status(status);
        if (status < 300 || !moved_) return Result::kOk;
    }
    return fail(Result::kFailed, "PG&E's pages lead from one to the next without an end");
}

PgeClient::Answer PgeClient::ask_opower(JsonSink& sink, const char* query, std::string_view point,
                                        std::string_view interval) {
    if (query) {
        url_.assign(kOpowerUrl);
        url_.append("dsm-graphql-v1/cws/graphql");
    }
    split_url();
    PgeDraft draft(work_, sizeof work_);
    begin_request(draft);
    draft.put("authorization: Bearer ");
    draft.put(opower_token_.view());
    if (!account_.customer.empty()) {
        draft.put("\r\nOpower-Selected-Entities: [\"urn:opower:customer:uuid:");
        draft.put(account_.customer.view());
        draft.put("\"]");
    }
    draft.put(query ? "\r\nContent-Type: application/json\r\n" : "\r\n");
    draft.end_headers();
    if (query) write_query(draft, query, point, interval);
    JsonBody body(sink, work_, sizeof work_);
    const int status = send(draft, query != nullptr, &body);
    if (status == kHttpUnauthorized && !signed_in_again_) {
        signed_out_ = true;
        return Answer::kSignedOut;
    }
    if (status >= 300) fail_status(status);
    if (status == 0 || status >= 300) return Answer::kFailed;
    if (body.is_good()) return Answer::kOk;
    unexpected();
    return Answer::kFailed;
}

__attribute__((noinline)) void PgeClient::write_query(PgeDraft& draft, const char* query, std::string_view point,
                                                      std::string_view interval) const {
    Text<80> customer("urn:opower:customer:uuid:");
    customer.append(account_.customer.view());
    Out out(draft);
    Json json(out);
    json.begin_object();
    json.key("query").string(query);
    json.key("variables").begin_object();
    json.key("customerUrn").string(customer.view());
    if (!point.empty()) {
        json.key("spUuid").string(point);
        json.key("timeInterval").string(interval);
        json.key("resolution").string("HOUR");
    }
    json.end_object().end_object();
    out.finish();
}

void PgeClient::begin_request(PgeDraft& draft) const {
    draft.put(kCommonHeaders);
    put_cookies(draft);
}

void PgeClient::put_cookies(PgeDraft& draft) const {
    const SigningIn* const signing_in = std::get_if<SigningIn>(&phase_);
    if (!signing_in) return draft.put(std::get_if<Reading>(&phase_)->cookies.view());
    const char* before = "Cookie: ";
    for (size_t at = 0; const auto cookie = signing_in->cookies.next(site(), path_.view(), at); before = "; ") {
        draft.put(before);
        draft.put(*cookie);
    }
    if (*before == ';') draft.put("\r\n");
}

int PgeClient::send(const PgeDraft& draft, bool is_post, BodySink* body) {
    const uint64_t spent_ms = clock_.uptime_ms() - began_ms_;
    const uint64_t step_ms = kStepSeconds * uint64_t{1000};
    if (!draft.fits()) fail(Result::kFailed, "PG&E wants more back than this board can send");
    if (spent_ms >= step_ms) fail(Result::kFailed, "no answer within %d seconds", kStepSeconds);
    if (!draft.fits() || spent_ms >= step_ms) return 0;

    const WebRequest request{url_.view(), draft.headers(), is_post ? std::optional(draft.body()) : std::nullopt,
                             static_cast<uint32_t>(std::min<uint64_t>(kRequestMs, step_ms - spent_ms))};
    body_ = body;
    moved_ = jar_is_full_ = false;
    const WebReply reply = internet_.ask(request, *this);
    body_ = nullptr;
    if (reply.status >= 400) return reply.status;
    if (jar_is_full_) {
        fail(Result::kFailed, "PG&E sent more cookies than this board can keep");
        return 0;
    }
    switch (reply.outcome) {
        case Outcome::kOk: return reply.status;
        case Outcome::kStopped:
            if (reply.status == 0) fail(Result::kFailed, "the board has too little free memory");
            return reply.status;
        case Outcome::kUnreachable: fail(Result::kFailed, "no connection to %s", host_.c_str()); break;
        case Outcome::kTlsFailed: fail(Result::kFailed, "no secure connection to %s", host_.c_str()); break;
        case Outcome::kTooSlow: fail(Result::kFailed, "no answer in time"); break;
        case Outcome::kBadReply: unexpected(); break;
    }
    return 0;
}

void PgeClient::on_header(std::string_view name, std::string_view value) {
    SigningIn* const signing_in = std::get_if<SigningIn>(&phase_);
    if (signing_in && same_ignoring_case(name, "set-cookie")) {
        jar_is_full_ |= !signing_in->cookies.store(site(), path_.view(), value, clock_.now());
    }
    if (same_ignoring_case(name, "location")) follow(value);
}

std::string_view PgeClient::site() const { return host_.view().substr(0, host_.view().find(':')); }

bool PgeClient::split_url() {
    std::string_view rest = url_.view();
    if (!starts_with(rest, kScheme)) return false;
    if (!std::all_of(rest.begin(), rest.end(), [](char c) { return c > ' ' && c <= '~'; })) return false;
    rest.remove_prefix(kScheme.size());
    const std::string_view host = rest.substr(0, rest.find_first_of("/?#"));
    const std::string_view path = rest.substr(host.size());
    const bool is_host = std::all_of(
        host.begin(), host.end(), [](char c) { return is_letter_or_digit(c) || c == '-' || c == '.' || c == ':'; });
    if (host.empty() || host.size() >= kHostBytes || !is_host || !(path.empty() || path[0] == '/')) return false;
    host_.assign(host);
    path_.assign(path.empty() ? "/" : path.substr(0, path.find_first_of("?#")));
    return !path.empty() || url_.append("/");
}

void PgeClient::follow(std::string_view location) {
    location = location.substr(0, location.find('#'));
    url_ = {};
    if (const size_t scheme = location.find("://"); scheme == location.npos || scheme > location.find_first_of("/?")) {
        url_.assign(kScheme);
        if (starts_with(location, "//")) {
            location.remove_prefix(2);
        } else {
            url_.append(host_.view());
            if (starts_with(location, "?")) {
                url_.append(path_.view());
            } else if (!starts_with(location, "/")) {
                url_.append(path_.view().substr(0, path_.view().rfind('/') + 1));
            }
        }
    }
    if (!url_.append(location)) url_ = {};
    moved_ = true;
}

void PgeClient::begin_step() {
    began_ms_ = clock_.uptime_ms();
    problem_ = {};
}

PgeClient::Result PgeClient::fail(Result result, const char* format, ...) {
    char text[sizeof problem_];
    va_list arguments;
    va_start(arguments, format);
    std::vsnprintf(text, sizeof text, format, arguments);
    va_end(arguments);
    problem_.assign(text);
    return result;
}

PgeClient::Result PgeClient::fail_status(int status) {
    if (status < 400) return unexpected();
    return fail(Result::kFailed, "%s answered with error %d", host_.c_str(), status);
}

PgeClient::Result PgeClient::unexpected() {
    return fail(Result::kFailed, "an unexpected reply from %s", host_.c_str());
}

}
