#pragma once

#include <optional>

#include "solar/pvs.hpp"
#include "solar/types.hpp"

namespace solar {

/// The payloads' formats; DESIGN.md section 2 has every byte.
inline constexpr uint8_t kStateVersion = 1;
inline constexpr uint8_t kDayVersion = 2;
inline constexpr uint8_t kReadingVersion = 2;

/// What is stored of a panel: 0.1 W and 0.01 Wh, so that most values take two bytes.
inline constexpr int32_t kPanelPowerStep = 100;
inline constexpr Micro kPanelEnergyStep = 10;

struct PanelSample {
    uint8_t id = 0;
    uint32_t measured = 0;
    std::optional<int32_t> power_kw;    ///< whole kPanelPowerStep
    std::optional<Micro> lifetime_kwh;  ///< whole kPanelEnergyStep
    std::optional<int16_t> temp_c10;
    std::optional<uint16_t> dc_volts10;
};

/// One successful poll.
struct ReadingRecord {
    uint32_t polled = 0;
    std::optional<SiteReading> site;
    int panel_count = 0;
    PanelSample panels[kMaxPanels];  ///< by id; only those with a new measurement
};

/// The numbers the differences in a sector refer to. Start each sector with a new one.
struct SectorValues {
    Micro site_kwh[3] = {};
    struct {
        Micro lifetime_kwh;
        int16_t temp_c10;
        uint16_t dc_volts10;
    } panels[kMaxPanels] = {};
};

/// Bytes written, or 0 if there is no room; `previous` moves on only when it isn't 0.
size_t encode_reading(const ReadingRecord& reading, SectorValues& previous, uint8_t* out, size_t room);

/// Reads kReadingVersion and older ones. Safe on any bytes. Every record of a sector must be decoded in turn; after a
/// failure `previous` is lost.
bool decode_reading(const uint8_t* payload, size_t size, uint8_t version, SectorValues& previous,
                    ReadingRecord& reading);

inline constexpr uint8_t kHourSolar = 1;
inline constexpr uint8_t kHourHome = 2;
inline constexpr uint8_t kHourGrid = 4;
inline constexpr uint8_t kHourGridDerived = 8;  ///< grid = home - solar, so it is not stored
inline constexpr uint8_t kHourEstimated = 16;   ///< holds energy from a gap, or a change of source
inline constexpr uint8_t kHourFull = 32;        ///< readings cover every second of it
inline constexpr uint8_t kHourMetered = 64;     ///< `metered` is the whole hour's; left out where metered_grid() has it

/// What charts and scales need of a day, at the front of its record.
struct DayTotals {
    static constexpr uint8_t kSolar = 1, kHome = 2, kGrid = 4, kEstimated = 8, kMixedHours = 16, kPanels = 32,
                             kTopHour = 64;

    uint32_t start = 0;  ///< local midnight
    uint8_t hours = 0;   ///< 23, 24 or 25
    uint8_t full_hours = 0;
    uint8_t flags = 0;
    Micro solar = 0;
    Micro home = 0;
    Micro grid = 0;
    uint32_t top_hour = 0;   ///< most solar or home energy in an hour that isn't estimated, if kTopHour
    uint32_t top_power = 0;  ///< highest power of one panel, mW
    uint32_t top_panel = 0;  ///< most energy one panel made between readings at most 25 min apart
    uint16_t readings = 0;   ///< whole-system readings that day
};

struct HourRecord {
    Micro solar = 0, home = 0, grid = 0;
    uint16_t covered = 0;  ///< only while the day is open: seconds spanned by regular solar readings
    uint8_t flags = 0;     ///< kHour...
    Micro metered = 0;     ///< the grid counter's own change, which a backwards sensor doesn't keep out of `grid`
};
/// What to check against the utility's meter: nothing unless readings cover the whole hour.
std::optional<Micro> metered_grid(const HourRecord& hour);

struct PanelDayRecord {
    int32_t energy = 0;
    int32_t steady = 0;     ///< only while the day is open: energy without gaps, for DayTotals::top_panel
    bool reported = false;  ///< it had a reading that day
    bool known = false;     ///< false: nothing before that reading to measure from
    bool estimated = false;
};
struct DayRecord {
    DayTotals totals;
    HourRecord hours[25];
    PanelDayRecord panels[kMaxPanels];  ///< by id
};

/// Bytes written, 0 if there is no room. The totals stay exact; hours and panels become whole Wh that still add up.
size_t encode_day(const DayRecord& day, uint8_t* out, size_t room);
/// Reads kDayVersion and older ones. Safe on any bytes.
bool decode_day(const uint8_t* payload, size_t size, uint8_t version, DayRecord& day);
/// Only the front of the record; nothing if it can't be one.
std::optional<DayTotals> decode_totals(const uint8_t* payload, size_t size, uint8_t version);

inline constexpr int kMaxModels = 8;
inline constexpr size_t kStateBytes = 6 + 2 + 2 * kHostBytes + kMaxModels * kModelBytes + kMaxPanels * 52;

}
