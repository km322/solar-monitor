#pragma once

#include <new>
#include <optional>
#include <string_view>
#include <variant>

#include "solar/cookies.hpp"
#include "solar/internet.hpp"
#include "solar/json.hpp"
#include "solar/json_reader.hpp"
#include "solar/pge_reads.hpp"
#include "solar/pvs_client.hpp"
#include "solar/timezone.hpp"

namespace solar {

/// For pge.com. `account` is the number of an electric account, or its last digits, or "". Must outlive the client.
struct PgeLogin {
    std::string_view username, password, account;
};

/// What PG&E gives for a one-time code. With it, the next sign-ins need no code for about 6 months.
struct PgeLoginData {
    Text<512> browser_cookie, validation_cookie;
    bool empty() const { return browser_cookie.empty() && validation_cookie.empty(); }
};

/// The ways PG&E can send a one-time code.
enum class PgeOption : uint8_t { kEmail, kPhone };
inline constexpr int kPgeOptions = 2;
/// PG&E's own name for it: "Email".
std::string_view pge_option_name(PgeOption option);

/// An electric account on Opower.
struct PgeAccount {
    enum class Readings : uint8_t { kHourly, kDaily, kMonthly };
    Text<40> customer, uuid;
    Text<24> number;
    Readings readings = Readings::kHourly;
    /// The billing account that was open when Opower listed it.
    int billing = 0;
};

struct PgeAccounts {
    static constexpr int kMax = 8;
    PgeAccount list[kMax];
    int count = 0;
    /// Opower listed someone, with an electric account or without.
    bool any_customer = false;
};

class ApexReply;
class PgeDraft;

/// One sign-in to pge.com, and PG&E's hourly readings from Opower, which runs its energy pages. PG&E offers no way in
/// for programs, so this does what the Python package opower 0.25.1 does for a PG&E home, request by request:
/// https://github.com/tronikos/opower, under the Apache License 2.0, which is in LICENSE-opower.txt.
/// Changed: written in C++ for one electric account and its hours, with limits on everything that PG&E sends.
///
/// It has about 18 KB, so it is there only while there is something to do. Each step takes 3 minutes at most.
class PgeClient final : private WebSink {
   public:
    enum class Result : uint8_t {
        kOk,
        /// PG&E wants a one-time code: see option_label(). Without any, it has sent the code already.
        kNeedsCode,
        /// PG&E did not accept the password or the code.
        kRejected,
        /// It may work later.
        kFailed,
        /// It won't: PG&E has no such electric account for this login, or no hourly readings for it.
        kNothingToRead,
    };
    static constexpr int kStepSeconds = 180;

    PgeClient(Internet& internet, const Clock& clock, const PgeLogin& login)
        : internet_(internet), clock_(clock), login_(login) {}

    /// Signs in and reads the hours from the day of `from` to now. With login_data(), PG&E asks for no code.
    Result pull(Time from);
    /// Has PG&E send the code.
    Result choose(PgeOption option);
    /// Once PG&E has taken the code, login_data() is worth keeping, and pull() comes next.
    Result submit(std::string_view code);

    PgeLoginData& login_data() { return login_data_; }
    /// Where the code would go, masked by PG&E, or "".
    std::string_view option_label(PgeOption option) const { return labels_[static_cast<int>(option)].view(); }
    /// Only after a pull() that was kOk.
    PgeHours& hours() { return reads().hours(); }
    /// For the hours of earlier pulls, until the next step.
    PgeHours& room_for_hours() { return *new (work_) PgeHours; }
    /// Why the last step didn't work. After kRejected it can have PG&E's own words, so it is not for everyone's eyes.
    std::string_view problem() const { return problem_.view(); }

   private:
    /// kStrange: a whole reply, but not one of Opower's. kSignedOut: HTTP 401 for the first time.
    enum class Answer : uint8_t { kOk, kFailed, kStrange, kSignedOut };
    enum class Page : uint8_t { kLogin, kDashboard };
    static constexpr int kMaxBilling = 16;

    struct SigningIn {
        CookieJar cookies;
        Text<1024> aura_token;
        /// From the newest reply that wants a code, or that accepted one.
        PgeLoginData fresh;
        Text<24> billing[kMaxBilling];
        PgeAccounts accounts;
    };

    struct Reading {
        explicit Reading(Time now) : reads(now) {}
        PgeReads reads;
        /// What Opower's own cookies became: a whole line, or "".
        Text<1024> cookies;
    };

    SigningIn& signing_in() { return *std::get_if<SigningIn>(&phase_); }
    PgeReads& reads() { return std::get_if<Reading>(&phase_)->reads; }

    void begin_step();
    Result sign_in_and_read(Time from);
    Result sign_in();
    Result read_opower_token();
    Result find_account();
    int list_billing_accounts();
    bool open_billing_account(int index);
    Answer read_accounts(int billing);
    Result pick_account(int& index);

    Result read_hours(Time from);
    /// Forgets the sign-in, but for the token, or what was read.
    void begin_reading(Time now);
    Answer read_list(Date first, Date last, bool with_cost, Time from = 0);
    Answer read_registers();

    /// Runs one of the Apex actions behind PG&E's pages. `write` adds what it needs to its JSON.
    template <class Write>
    Result act(Page page, const char* classname, const char* method, ApexReply& reply, Write write);
    template <class Write>
    void write_action(PgeDraft& draft, Page page, const char* classname, const char* method, Write write) const;
    /// Opens the page at url_ and those it leads to.
    Result open_page(BodySink* body);
    /// Asks for url_, or sends it a GraphQL query.
    Answer ask_opower(JsonSink& sink, const char* query = nullptr, std::string_view point = {},
                      std::string_view interval = {});
    void write_query(PgeDraft& draft, const char* query, std::string_view point, std::string_view interval) const;

    void begin_request(PgeDraft& draft) const;
    void put_cookies(PgeDraft& draft) const;
    /// The HTTP status, or 0 with a problem().
    int send(const PgeDraft& draft, bool is_post, BodySink* body);
    void on_header(std::string_view name, std::string_view value) override;
    bool on_body(std::string_view piece) override { return body_ && body_->on_body(piece); }
    /// Without a port.
    std::string_view site() const;
    /// Gets host_ and path_ out of url_. False if it is not an address for HTTPS.
    bool split_url();
    void follow(std::string_view location);

    Result fail(Result result, const char* format, ...) __attribute__((format(printf, 3, 4)));
    Result fail_status(int status);
    Result unexpected();

    Internet& internet_;
    const Clock& clock_;
    const PgeLogin& login_;
    uint64_t began_ms_ = 0;
    PgeLoginData login_data_;
    Text<80> labels_[kPgeOptions];
    std::optional<PgeOption> chosen_;
    Text<240> problem_;
    PgeAccount account_;
    Text<2048> opower_token_;
    bool signed_out_ = false;
    bool signed_in_again_ = false;

    /// Of the request that is being made. A reply that leads elsewhere changes url_.
    Text<1536> url_;
    Host host_;
    Text<160> path_;
    BodySink* body_ = nullptr;
    bool moved_ = false;
    bool jar_is_full_ = false;
    /// A request's headers and body, then the values of its reply, one after the other.
    alignas(PgeHours) char work_[5120];
    static_assert(sizeof work_ >= sizeof(PgeHours));

    std::variant<SigningIn, Reading> phase_;
};

}
