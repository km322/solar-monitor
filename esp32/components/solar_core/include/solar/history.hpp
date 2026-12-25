#pragma once

#include <optional>
#include <string_view>

#include "solar/pvs.hpp"
#include "solar/records.hpp"
#include "solar/types.hpp"

namespace solar {

/// Energy over a run of whole local hours: one chart bucket.
struct Energy {
    std::optional<Micro> solar, home, grid;  ///< kWh; nothing = no data
    bool estimated = false;
    bool complete = false;  ///< regular readings cover all of it
    bool has_data() const { return solar || home || grid; }
};

/// For the fixed chart scales.
struct Peaks {
    std::optional<Micro> hour;  ///< most solar or home energy in one hour, estimated ones left out
    std::optional<Micro> day;   ///< the same for whole local days
};

struct PanelPeaks {
    int32_t power_kw = 0;  ///< millionths
    Micro day_kwh = 0;
};

struct StoredReading {
    Time polled = 0;
    SiteReading site;
};

/// Home usage below kNegativeHomeKw: a sensor reads backwards.
struct BelowZero {
    int count = 0;
    Micro lowest_kw = 0;
    Time last = 0;
};
inline constexpr Micro kNegativeHomeKw = -100'000;
inline constexpr int kBelowZeroDays = 7;

struct PanelInfo {
    uint8_t id = 0;
    std::string_view serial;  ///< valid while the lock is held
    std::string_view model;
    Time first_seen = 0;
    PanelSample last;         ///< its newest reading
    bool made_energy = true;  ///< see EnergyEngine::made_energy
};

struct PanelDay {
    std::optional<Micro> kwh;  ///< nothing: no reading that day, or none before it to measure from
    bool estimated = false;
    bool reported = false;  ///< it had a reading that day
};

class ReadingVisitor {
   public:
    /// False: no more of them.
    virtual bool on_reading(const ReadingRecord& reading) const = 0;

   protected:
    ~ReadingVisitor() = default;
};

/// A visitor made of a function.
template <class Visit>
class ReadingVisit final : public ReadingVisitor {
   public:
    explicit ReadingVisit(Visit visit) : visit_(visit) {}
    bool on_reading(const ReadingRecord& reading) const override { return visit_(reading); }

   private:
    Visit visit_;
};

/// What the answers need from the stored history.
class HistoryReader {
   public:
    virtual std::optional<StoredReading> latest() const = 0;
    /// Midnight of the first day with a site reading.
    virtual std::optional<Time> first_day() const = 0;
    /// A grid counter has ever been seen.
    virtual bool has_grid() const = 0;

    /// `from` and `to` are local hour marks.
    virtual Energy energy(Time from, Time to) const = 0;
    /// `from` and `to` are midnights.
    virtual Peaks peaks(Time from, Time to) const = 0;
    virtual bool site_read_on(Time midnight) const = 0;

    /// In whole hours, at most kBelowZeroDays back.
    virtual std::optional<BelowZero> home_below_zero(Time since) const = 0;
    virtual std::optional<Time> producing_since(Time now) const = 0;

    /// Every serial with a reading, replaced ones too.
    virtual int panel_count() const = 0;
    /// In order of serial number.
    virtual PanelInfo panel(int index) const = 0;
    virtual PanelDay panel_day(uint8_t id, Time midnight) const = 0;
    /// Of the days that start at or after `from`.
    virtual PanelPeaks panel_peaks(Time from) const = 0;
    /// Every stored reading that may have a panel measured at `from` or later, oldest first; some without one too.
    virtual void visit_readings(Time from, const ReadingVisitor& visitor) const = 0;
    /// The oldest stored reading, when there were older ones that are gone.
    virtual std::optional<Time> readings_gone_before() const = 0;

    /// The first day that starts after `after`, which moves on to it; null at the end. Valid while the lock is
    /// held.
    virtual const DayRecord* next_day(Time& after) const = 0;

   protected:
    ~HistoryReader() = default;
};

}
