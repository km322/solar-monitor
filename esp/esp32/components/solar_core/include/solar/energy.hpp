#pragma once

#include <optional>

#include "solar/pvs.hpp"
#include "solar/records.hpp"
#include "solar/timezone.hpp"
#include "solar/types.hpp"

namespace solar {

inline constexpr int kGapSeconds = 25 * 60;
inline constexpr Micro kJitter = 10'000;                ///< a smaller decrease counts as no change
inline constexpr Micro kEstimateMin = 1'000;            ///< less energy than this from a gap is not flagged
inline constexpr Micro kSiteMaxKw = 100 * kOne;         ///< faster changes are bad data
inline constexpr Micro kPanelMaxKw = 1 * kOne;
inline constexpr int kFinalSeconds = 9'000;             ///< how long a drop may still turn out to be bad reads
inline constexpr int kCloseSeconds = 3 * kHourSeconds;  ///< how long a day stays open after its end
static_assert(kFinalSeconds + kGapSeconds < kCloseSeconds, "a day must be written from final hours only");
inline constexpr int kPanelLookback = 3 * kDaySeconds;  ///< an older reading is no baseline for a panel's day
inline constexpr Micro kProducingKw = 50'000;
inline constexpr Micro kFlowKw = 50'000;                ///< up to this, no power comes from or goes to the grid
inline constexpr int kRedSeconds = kDaySeconds;         ///< producing time without energy that turns a panel red

/// One whole-system reading, as much of it as the energy math needs.
struct SiteSample {
    Micro solar = 0, home = 0, grid = 0;  ///< lifetime counters
    uint32_t time = 0;
    Source source = Source::kLivedata;
    uint8_t has = 0;  ///< kHourSolar, kHourHome, kHourGrid
};

/// The energy of up to two days by the hour, and where the counters were at the last reading counted.
class SiteSums {
   public:
    explicit SiteSums(const TimeZone& zone) : zone_(&zone) {}

    /// Forgets everything.
    void begin(uint32_t closed_until);
    /// Counts readings[index]. The later ones only show whether a counter that dropped comes back.
    void count(const SiteSample* readings, int size, int index);
    /// 23 to 25 of them; null if that day has none.
    const HourRecord* hours(uint32_t day_start) const;
    /// Leaves out all hours before `time` from now on.
    void close_until(uint32_t time) { closed_until_ = time; }

   private:
    /// Solar or home, which only go up.
    struct Counter {
        Micro value = 0;
        uint32_t time = 0;        ///< of the last good reading, 0 = none yet
        uint32_t bad_until = 0;   ///< readings before this are bad
        bool bad_counts = false;  ///< the change from the last good reading to `bad_until` is believable
        bool first = false;       ///< the last good reading is the first of its series
    };
    struct Interval {
        uint32_t from = 0;
        uint32_t to = 0;
        Micro energy = 0;
    };
    struct Day {
        uint32_t start = 0;
        uint32_t end = 0;
        HourRecord hours[25];
    };

    /// The valid interval of the counter that ends at this reading or, in a run of bad reads, contains it.
    std::optional<Interval> advance(Counter& counter, Micro SiteSample::* value, uint8_t flag,
                                    const SiteSample* readings, int size, int index);
    /// The part of a regular interval's energy that belongs to the hour before its last one.
    static Micro before_last_hour(const Interval& interval);
    void share(uint8_t flag, Micro HourRecord::* sum, const Interval& interval, Micro before);
    /// Counts the grid counter alone, for HourRecord::metered.
    void meter(const Interval& change);
    HourRecord* hour_at(uint32_t time);

    const TimeZone* zone_;
    uint32_t closed_until_ = 0;
    Counter solar_, home_;
    Micro grid_value_ = 0;
    uint32_t grid_time_ = 0;
    bool grid_alone_ = false;     ///< solar or home had no value at grid_time_
    uint32_t metered_from_ = 0;   ///< the grid counter's readings have no gap since then
    uint32_t derived_until_ = 0;  ///< grid = home - solar is known up to here
    Source source_ = Source::kLivedata;
    Day days_[2];
};

/// One panel's lifetime counter. Turns each reading into energy when it comes, by the rules of DESIGN.md section 1.
class PanelCounter {
   public:
    /// Counts a reading of the day that starts at `day_start` into `today`, which may be null. Returns the energy since
    /// the reading before; nothing if there is none to measure from.
    std::optional<Micro> count(const PanelSample& sample, uint32_t day_start, PanelDayRecord* today);

    /// It could measure energy at least once, even if that was 0.
    bool has_interval() const { return has_interval_; }
    /// The first of the low readings that may still turn out to be bad ones; 0 = none.
    uint32_t low_since() const { return drop_time_ ? drop_from_ : 0; }
    /// This next reading shows that they were.
    bool recovers_with(const PanelSample& sample) const;

   private:
    /// Remembers what a drop of the counter hides, and puts it back when the counter recovers.
    void follow_drop(const PanelSample& sample, uint32_t day_start, PanelDayRecord* today);
    std::optional<Micro> count_energy(const PanelSample& sample, uint32_t day_start, PanelDayRecord* today);

    Micro value_ = 0;
    Micro drop_value_ = 0;        ///< before the drop that may still turn out to be bad reads
    uint32_t time_ = 0;           ///< of `value_`, 0 = none yet
    uint32_t drop_time_ = 0;      ///< of `drop_value_`, 0 = no such drop
    uint32_t drop_from_ = 0;      ///< the first low reading
    uint32_t drop_day_ = 0;       ///< the day `before_drop_` is about
    PanelDayRecord before_drop_;  ///< put back when the counter recovers on the same day
    bool first_ = false;          ///< `value_` is the first of its series
    bool has_interval_ = false;
};

/// Gets every day that is over, oldest first, to write it to the day log.
class DaySink {
   public:
    virtual void on_day_over(const DayRecord& day) = 0;

   protected:
    ~DaySink() = default;
};

/// Turns counter readings into energy per hour and per panel day, one reading at a time, by the rules of
/// DESIGN.md section 1. The same calls serve new readings and the replay of stored ones.
class EnergyEngine {
   public:
    explicit EnergyEngine(const TimeZone& zone) : zone_(&zone), final_(zone), now_(zone) {}

    /// Forgets everything. Nothing before `closed_until`, the end of the newest stored day, is counted again.
    void begin(uint32_t closed_until);

    /// Counts one reading and hands over, in `scratch`, every day that ended kCloseSeconds or more before it.
    void add(const ReadingRecord& reading, DaySink& days, DayRecord& scratch);

    /// Works out the hours that are not final yet. Call it after add(), once after a whole replay.
    void update();

    /// Another panel gets this id.
    void forget_panel(uint8_t panel);

    /// The newest open day (`index` 0) or the one before it (1) as it stands; false if there is none.
    bool open_day(int index, DayRecord& day) const;

    std::optional<uint32_t> producing_since(Time now) const;
    /// The panel made energy in the last 24 hours of producing time, or there is no way to tell.
    bool made_energy(uint8_t panel) const;

   private:
    /// What is counted once and for all when the reading comes.
    struct OpenDay {
        uint32_t start = 0;  ///< 0: not in use
        uint32_t end = 0;
        uint32_t switched = 0;  ///< bit i: a change of source touches hour i
        uint32_t top_power = 0;
        uint16_t readings = 0;
        PanelDayRecord panels[kMaxPanels];
    };
    struct PanelTrack {
        PanelCounter counter;
        uint32_t energy_mark = 0;    ///< producing_ when it last had made more than 1 Wh
        uint32_t interval_mark = 0;  ///< producing_ at its last interval, whatever its energy
        int32_t pending = 0;         ///< energy since energy_mark, up to 1 Wh
        bool has_mark = false;
    };
    /// 2.5 hours of polls and some to spare. When it is full, the oldest reading is final early.
    static constexpr int kWindow = 40;

    void add_to_window(uint32_t polled, const SiteReading& site);
    void settle(uint32_t polled);
    void count_site(uint32_t polled, const SiteReading& site, DaySink& days, DayRecord& scratch);
    void count_panel(const PanelSample& sample, uint32_t day_start, OpenDay* day);
    /// The open day that holds `time`. Opens it if need be and closes the oldest to make room; null for a day that is
    /// stored already, or while both open days may still change.
    OpenDay* day_at(uint32_t time, uint32_t polled, DaySink& days, DayRecord& scratch);
    /// Where in open_ the older day is; one not in use counts as older.
    int older_day() const { return open_[0].start < open_[1].start ? 0 : 1; }
    void close(OpenDay& day, DaySink& days, DayRecord& scratch);
    static void fill(const OpenDay& open, const SiteSums& sums, DayRecord& day);

    const TimeZone* zone_;
    uint32_t closed_until_ = 0;
    int waiting_ = 0;
    SiteSample window_[kWindow];  ///< the readings that aren't final yet
    SiteSums final_;
    SiteSums now_;  ///< final_ plus the window; what the answers use
    OpenDay open_[2];
    Source source_ = Source::kLivedata;
    uint32_t last_site_ = 0;
    uint32_t producing_ = 0;       ///< seconds of producing time since the oldest stored reading
    uint32_t producing_from_ = 0;  ///< start of the current run, 0 = not producing
    PanelTrack panels_[kMaxPanels];
};

}
