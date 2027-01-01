#pragma once

#include "solar/history.hpp"
#include "solar/pge_client.hpp"
#include "solar/timezone.hpp"

namespace solar {

/// What the pulls left behind.
struct PgeStatus {
    /// 0 = never.
    Time last_sync = 0;
    Time last_attempt = 0;
    Text<288> last_error;
    /// How often in a row PG&E did not accept the username and password.
    uint8_t rejections = 0;
    /// The daily pull stopped because PG&E wants a code.
    bool needs_code = false;
};

/// Keeps the check's data where a restart or an update leaves it alone.
class PgeStore {
   public:
    /// A PgeStatus, a PgeLoginData and a PgeHours, each as it is in memory.
    enum class Part : uint8_t { kStatus, kLogin, kHours };
    /// False, and `data` is as it was, if there is none of exactly this size.
    virtual bool load(Part part, void* data, size_t size) = 0;
    virtual bool save(Part part, const void* data, size_t size) = 0;

   protected:
    ~PgeStore() = default;
};

/// Has memory for a client only while there is something to do.
class PgeRoom {
   public:
    /// A new client, or null if too little memory is free.
    virtual PgeClient* open() = 0;
    virtual void close() = 0;

   protected:
    ~PgeRoom() = default;
};

/// Pulls PG&E's hours once a day from 6 AM, and when somebody asks, by the rules of solar_monitor/pge_sync.py. The
/// daily pull never has a code sent, which nobody would expect: it stops, and says so. After two rejections in a row
/// it stops too, so that the pge.com account doesn't get locked, until a pull from the dashboard works or the setup
/// page gets another login.
class PgeSync {
   public:
    static constexpr int kWindowDays = 45;
    static constexpr int kDailyFromHour = 6;
    static constexpr int kDailyGapSeconds = 20 * kHourSeconds;
    static constexpr int kCodeWaitSeconds = 10 * 60;
    static constexpr int kPauseAfter = 2;

    enum class State : uint8_t {
        kIdle,
        kRunning,
        /// PG&E waits for where to send a code.
        kChoose,
        /// It waits for the code.
        kCode,
    };
    /// What came of a request: 200, or an HTTP error and why.
    struct Answer {
        int status = 200;
        const char* error = nullptr;
    };

    PgeSync(PgeRoom& room, PgeStore& store, const HistoryReader& history, const TimeZone& zone, const Clock& clock,
            Lock& lock);

    /// For the web server's task, under the lock. These only leave a wish, so the state is then kRunning.
    void pull();
    Answer choose(std::string_view option);
    Answer submit(std::string_view code);

    State state() const;
    const PgeStatus& status() const { return status_; }
    bool paused() const { return status_.rejections >= kPauseAfter; }
    /// Where the code would go, or "" if PG&E doesn't offer that.
    std::string_view option_label(PgeOption option) const { return labels_[static_cast<int>(option)].view(); }
    void read_hours(PgeHours& hours) const;

    /// For the PVS task, which must not hold the lock: one wish, or the daily pull if the PVS was read just now. Takes
    /// 3 minutes at most.
    void work(bool after_poll);
    /// For the PVS task too: ends a sign-in that waits, because an update needs its memory.
    void cancel();

   private:
    /// kFetch: the rest of a pull whose code was right.
    enum class Wish : uint8_t { kNone, kPull, kChoose, kSubmit, kFetch };

    Answer refuse_unless(State wanted) const;
    bool due() const;
    Time window_start() const;
    void start_pull(bool daily);
    void fetch(bool daily);
    void send_choice();
    void send_code();
    bool save_hours();
    void wait_for(State state);
    void end_sign_in();
    /// Ends the sign-in, with what the dashboard says about it.
    void give_up(PgeClient::Result result);
    void fail(const char* error);
    /// `change(status_)` under the lock, then into the store.
    template <class Change>
    void record(Change change);

    PgeRoom& room_;
    PgeStore& store_;
    const HistoryReader& history_;
    const TimeZone& zone_;
    const Clock& clock_;
    Lock& lock_;

    PgeStatus status_;
    /// What the sign-in waits for: kIdle, kChoose or kCode. The client is there except in kIdle.
    State waits_for_ = State::kIdle;
    uint64_t waiting_since_ms_ = 0;
    Text<80> labels_[kPgeOptions];
    Wish wish_ = Wish::kNone;
    PgeOption choice_ = PgeOption::kEmail;
    Text<11> code_;
    /// Only work() uses it.
    PgeClient* client_ = nullptr;
};

}
