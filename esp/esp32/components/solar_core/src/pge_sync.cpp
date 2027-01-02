#include "solar/pge_sync.hpp"

#include <algorithm>
#include <cstdio>
#include <cstdlib>

#include "solar/pge_view.hpp"
#include "text.hpp"

namespace solar {
namespace {

constexpr int kBadRequest = 400;
constexpr int kConflict = 409;
constexpr size_t kMinDigits = 4;

constexpr char kBusy[] = "PG&E is busy with another request. Wait for it to finish, then try again.";
constexpr char kNotWaiting[] =
    "PG&E is not waiting for a sign-in code. Press Pull from PG&E now to start again.";
constexpr char kFirstChoose[] = "First choose where PG&E should send the code.";
constexpr char kAlreadySent[] = "PG&E has already sent the code. Enter it, or get a new one.";
constexpr char kNoSuchOption[] = "Choose one of the ways PG&E offered to send the code.";
constexpr char kNotACode[] = "Enter the code PG&E sent: 4 to 10 digits.";
constexpr char kWrongCode[] = "That code didn't work. Check it, or get a new one.";
constexpr char kCodeTimedOut[] = "The code request timed out. Pull again to get a new code.";
constexpr char kLoginRejected[] =
    "PG&E did not accept the username or password. To correct them, hold the board's BOOT button for 5 seconds and use "
    "its setup page.";
constexpr char kNoMemory[] = "The board has too little free memory for the PG&E check now. Try again later.";
constexpr char kNotSaved[] = "The board could not save PG&E's hours. Try again later.";

}

PgeSync::PgeSync(PgeRoom& room, PgeStore& store, const HistoryReader& history, const TimeZone& zone,
                 const Clock& clock, Lock& lock)
    : room_(room), store_(store), history_(history), zone_(zone), clock_(clock), lock_(lock) {
    store_.load(PgeStore::Part::kStatus, &status_, sizeof status_);
}

void PgeSync::pull() {
    if (state() != State::kRunning) wish_ = Wish::kPull;
}

PgeSync::Answer PgeSync::choose(std::string_view option) {
    if (const Answer refused = refuse_unless(State::kChoose); refused.error) return refused;
    for (const PgeOption offered : {PgeOption::kEmail, PgeOption::kPhone}) {
        if (option != pge_option_name(offered) || option_label(offered).empty()) continue;
        choice_ = offered;
        wish_ = Wish::kChoose;
        return {};
    }
    return {kBadRequest, kNoSuchOption};
}

PgeSync::Answer PgeSync::submit(std::string_view code) {
    Text<sizeof code_> digits;
    bool good = true;
    for (const char& c : code) {
        if (trimmed({&c, 1}).empty()) continue;
        good &= c >= '0' && c <= '9' && digits.append({&c, 1});
    }
    if (!good || digits.view().size() < kMinDigits) return {kBadRequest, kNotACode};
    if (const Answer refused = refuse_unless(State::kCode); refused.error) return refused;
    code_ = digits;
    wish_ = Wish::kSubmit;
    return {};
}

PgeSync::Answer PgeSync::refuse_unless(State wanted) const {
    const State now = state();
    if (now == wanted) return {};
    switch (now) {
        case State::kRunning: return {kConflict, kBusy};
        case State::kChoose: return {kConflict, kFirstChoose};
        case State::kCode: return {kConflict, kAlreadySent};
        case State::kIdle: break;
    }
    return {kConflict, kNotWaiting};
}

PgeSync::State PgeSync::state() const { return wish_ == Wish::kNone ? waits_for_ : State::kRunning; }

void PgeSync::read_hours(PgeHours& hours) const {
    if (!store_.load(PgeStore::Part::kHours, &hours, sizeof hours)) hours.begin(clock_.now());
}

void PgeSync::work(bool after_poll) {
    Wish wish;
    bool daily = false;
    bool timed_out = false;
    {
        const Guard guard(lock_);
        daily = after_poll && wish_ == Wish::kNone && due();
        if (daily) wish_ = Wish::kPull;
        wish = wish_;
        timed_out = wish == Wish::kNone && waits_for_ != State::kIdle &&
                    clock_.uptime_ms() - waiting_since_ms_ >= kCodeWaitSeconds * uint64_t{1000};
        if (timed_out) waits_for_ = State::kIdle;
    }
    switch (wish) {
        case Wish::kNone:
            if (!timed_out) return;
            end_sign_in();
            return fail(kCodeTimedOut);
        case Wish::kPull: start_pull(daily); break;
        case Wish::kChoose: send_choice(); break;
        case Wish::kSubmit: send_code(); break;
        case Wish::kFetch: fetch(false); break;
    }
    const Guard guard(lock_);
    const bool fetch_next = wish == Wish::kSubmit && waits_for_ == State::kIdle && client_;
    wish_ = fetch_next ? Wish::kFetch : Wish::kNone;
}

void PgeSync::cancel() {
    if (!client_) return;
    end_sign_in();
    {
        const Guard guard(lock_);
        wish_ = Wish::kNone;
    }
    fail(kCodeTimedOut);
}

bool PgeSync::due() const {
    if (waits_for_ != State::kIdle || paused() || status_.needs_code || !clock_.is_set()) return false;
    const Time now = clock_.now();
    return zone_.local(now).hour >= kDailyFromHour && std::llabs(now - status_.last_attempt) >= kDailyGapSeconds;
}

Time PgeSync::window_start() const {
    const Guard guard(lock_);
    return first_day_checked(history_, zone_, clock_.now() - kWindowDays * kDaySeconds);
}

void PgeSync::start_pull(bool daily) {
    end_sign_in();
    client_ = room_.open();
    if (!client_) return fail(kNoMemory);
    store_.load(PgeStore::Part::kLogin, &client_->login_data(), sizeof(PgeLoginData));
    fetch(daily);
}

void PgeSync::fetch(bool daily) {
    const Time now = clock_.now();
    record([&](PgeStatus& status) { status.last_attempt = now; });
    const PgeClient::Result result = client_->pull(window_start());
    if (result == PgeClient::Result::kNeedsCode) {
        if (!daily) {
            const Guard guard(lock_);
            bool any = false;
            for (const PgeOption option : {PgeOption::kEmail, PgeOption::kPhone}) {
                const std::string_view label = client_->option_label(option);
                const std::string_view shown = trimmed(label);
                labels_[static_cast<int>(option)].assign(label.empty()   ? ""
                                                         : shown.empty() ? pge_option_name(option)
                                                                         : shown);
                any |= !label.empty();
            }
            waits_for_ = any ? State::kChoose : State::kCode;
            waiting_since_ms_ = clock_.uptime_ms();
        } else {
            end_sign_in();
        }
        return record([&](PgeStatus& status) {
            status.last_error = {};
            status.rejections = 0;
            status.needs_code |= daily;
        });
    }
    if (result != PgeClient::Result::kOk) return give_up(result);
    const bool saved = save_hours();
    end_sign_in();
    if (!saved) return fail(kNotSaved);
    record([&](PgeStatus& status) {
        status = {};
        status.last_sync = status.last_attempt = now;
    });
}

bool PgeSync::save_hours() {
    PgeHours& hours = client_->hours();
    PgeHours& older = client_->room_for_hours();
    if (store_.load(PgeStore::Part::kHours, &older, sizeof older)) hours.add(older);
    return store_.save(PgeStore::Part::kHours, &hours, sizeof hours);
}

void PgeSync::send_choice() {
    const PgeClient::Result result = client_->choose(choice_);
    if (result != PgeClient::Result::kOk) return give_up(result);
    {
        const Guard guard(lock_);
        waits_for_ = State::kCode;
        waiting_since_ms_ = clock_.uptime_ms();
    }
    record([](PgeStatus& status) { status.last_error = {}; });
}

void PgeSync::send_code() {
    const PgeClient::Result result = client_->submit(code_.view());
    code_ = {};
    if (result == PgeClient::Result::kRejected) return fail(kWrongCode);
    if (result != PgeClient::Result::kOk) return give_up(result);
    store_.save(PgeStore::Part::kLogin, &client_->login_data(), sizeof(PgeLoginData));
    record([](PgeStatus& status) {
        status.last_error = {};
        status.needs_code = false;
    });
    const Guard guard(lock_);
    waits_for_ = State::kIdle;
}

void PgeSync::end_sign_in() {
    if (client_) room_.close();
    client_ = nullptr;
    const Guard guard(lock_);
    waits_for_ = State::kIdle;
}

void PgeSync::give_up(PgeClient::Result result) {
    Text<sizeof status_.last_error> error;
    if (result == PgeClient::Result::kFailed) {
        char text[sizeof error];
        std::snprintf(text, sizeof text, "Could not reach PG&E (%s). Try again later.", client_->problem().data());
        error.assign(text);
    } else {
        error.assign(result == PgeClient::Result::kRejected ? kLoginRejected : client_->problem());
    }
    end_sign_in();
    if (result != PgeClient::Result::kRejected) return fail(error.c_str());
    record([&](PgeStatus& status) {
        status.rejections = static_cast<uint8_t>(std::min(status.rejections + 1, kPauseAfter));
        status.last_error = error;
    });
}

void PgeSync::fail(const char* error) {
    if (status_.last_error.view() == error) return;
    record([&](PgeStatus& status) { status.last_error.assign(error); });
}

template <class Change>
void PgeSync::record(Change change) {
    {
        const Guard guard(lock_);
        change(status_);
    }
    store_.save(PgeStore::Part::kStatus, &status_, sizeof status_);
}

}
