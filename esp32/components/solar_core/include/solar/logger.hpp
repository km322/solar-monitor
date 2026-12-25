#pragma once

#include <atomic>
#include <optional>
#include <string_view>

#include "solar/pvs_client.hpp"

namespace solar {

inline constexpr int kPollSeconds = 300;
inline constexpr int kPollOffsetSeconds = 45;
inline constexpr int kRetrySeconds[] = {60, 120, 300};
inline constexpr int kSearchAfterSeconds = 3 * 60;
inline constexpr int kSearchEverySeconds = 3 * 60;
inline constexpr int kStuckSeconds = 3 * kPollSeconds + 120;
inline constexpr int kClockToleranceSeconds = 30;
inline constexpr uint64_t kInternetTimeTrustMs = 86'400'000;
inline constexpr int kFutureSeconds = 10 * 60;

/// The next aligned poll strictly after `now`.
Time next_poll(Time now);
/// Sooner while retrying.
int seconds_to_next_poll(Time now, int failures);

/// Where readings are kept; HistoryStore is the real one.
class ReadingStore {
   public:
    /// kTooOld: not newer than newest().
    enum class Added : uint8_t { kStored, kTooOld, kFlashError };
    virtual Added add(Time polled, const Readings& readings) = 0;
    /// The newest reading; 0 = none.
    virtual Time newest() const = 0;
    /// Forgets readings later than `now` and days not over by then.
    virtual void drop_after(Time now) = 0;
    /// Where the PVS last answered; may be empty.
    virtual const Host& pvs_host() const = 0;
    /// Writes flash only when it changed.
    virtual void remember_pvs_host(const Host& host) = 0;

   protected:
    ~ReadingStore() = default;
};

/// The newest poll since the board started. `failures` counts those in a row.
struct PollStatus {
    std::optional<Time> last;
    bool ok = false;
    std::optional<Time> last_good;
    int failures = 0;
    Text<160> error;
};

class Logger {
   public:
    Logger(PvsClient& client, Transport& transport, Scanner& scanner, ReadingStore& store, Clock& clock,
           Readings& readings, Lock& lock);

    /// `configured` is the address from the setup page, or empty to search for the PVS. An address
    /// found by an earlier search is used first, until the configured one changes.
    void begin(const Host& configured, const Serial& serial);

    /// One poll: identity, live data, meters if live data is not usable, panels, store. After a
    /// failure it searches when due (never after a refused login). True if a reading was stored.
    ///
    /// The clock: when it isn't set, or internet time has been missing for a day and it is more than
    /// 30 s off, the PVS's live time sets it, but never to before the firmware was built or more than 10
    /// minutes before the newest stored reading. Without either nothing is stored. If that reading is more
    /// than 10 minutes in the future, the clock was wrong back then: when internet time from the last day
    /// and the PVS's time agree now, such readings are dropped; else the poll fails and says so.
    bool poll();

    /// Read these two under the lock.
    const PollStatus& status() const { return status_; }
    const Host& host() const { return host_; }

   private:
    PvsResult read_pvs();
    void follow_pvs_clock();
    const char* store_reading(Time now);
    bool fail(const char* error);
    bool search_due(bool at_once) const;
    void search();

    PvsClient& client_;
    Transport& transport_;
    Scanner& scanner_;
    ReadingStore& store_;
    Clock& clock_;
    Readings& readings_;
    Lock& lock_;
    Host host_;
    Serial serial_;
    PollStatus status_;
    uint64_t failing_since_ms_ = 0;
    std::optional<uint64_t> searched_ms_;
};

/// The PVS's own time and the powers it reported then.
struct LiveReading {
    Time time = 0;
    std::optional<Micro> solar_kw, grid_kw, home_kw;
};

/// Live power for open Home screens, read in the background while someone asks for it. The answer
/// is always the newest reading already here, so the web server never waits for the PVS.
class LiveFeed {
   public:
    static constexpr int kMaxAgeSeconds = 60;
    static constexpr uint32_t kHoldMs = 4'000;
    static constexpr uint32_t kRetryMs = 30'000;
    /// Keeps reading this long after the last request.
    static constexpr uint32_t kWantedMs = 15'000;

    explicit LiveFeed(Lock& lock) : lock_(lock) {}

    /// For each /api/live, with the lock held. Nothing: {"ok": false}.
    std::optional<LiveReading> read(Time now, uint64_t uptime_ms);

    /// On the PVS task; these take the lock themselves, not while the PVS is being asked.
    bool due(uint64_t uptime_ms) const;
    void refresh(PvsClient& client, const Clock& clock);

   private:
    Lock& lock_;
    std::optional<LiveReading> reading_;
    uint64_t wanted_until_ms_ = 0;
    uint64_t next_ms_ = 0;
};

/// Everything the board's one PVS task does, one step at a time.
class PvsWorker {
   public:
    /// The longest sleep between steps, so that a wish for live readings is soon noticed.
    static constexpr uint32_t kIdleMs = 1'000;

    PvsWorker(Logger& logger, LiveFeed& live, PvsClient& client, const Clock& clock)
        : logger_(logger), live_(live), client_(client), clock_(clock) {}

    /// A poll if one is due, else a live reading if one is wanted. The milliseconds to sleep until the next.
    uint32_t step();

    /// True when no poll has started for kStuckSeconds. Asked by another task, which then restarts.
    bool stuck(uint64_t uptime_ms) const;

   private:
    Logger& logger_;
    LiveFeed& live_;
    PvsClient& client_;
    const Clock& clock_;
    uint64_t next_poll_ms_ = 0;
    std::atomic<uint32_t> last_start_s_ = 0;
};

}
