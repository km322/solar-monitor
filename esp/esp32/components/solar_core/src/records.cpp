#include "solar/records.hpp"

#include <algorithm>
#include <cstdlib>

#include "bytes.hpp"
#include "solar/number.hpp"

namespace solar {
namespace {

constexpr uint8_t kFromMeters = 1, kHasSite = 2, kHasPvsTime = 4, kHasPanels = 8, kSomeIncomplete = 16;
constexpr uint8_t kNoPower = 1, kNoLifetime = 2, kNoTemperature = 4, kNoVolts = 8, kOwnTime = 16;
constexpr uint8_t kEstimatedPanels = 1, kUnknownPanels = 2;
constexpr int64_t kMaxTime = UINT32_MAX;
constexpr Micro kMaxDay = (Micro{1} << 39) - 1;
constexpr size_t kTotalsBytes[] = {0, 40, 36};  ///< by version
constexpr Micro kWattHour = 1'000;
constexpr int kMaxEnergyBits = 21;  ///< as millionths of a kWh, more would not fit into PanelDayRecord::energy
/// Counters that disagree by less than this in an hour are all right.
constexpr Micro kSameGrid = 10'000;

class PanelSet {
   public:
    void add(int id) { bits_ |= uint64_t{1} << id; }
    bool has(int id) const { return bits_ >> id & 1; }
    bool empty() const { return bits_ == 0; }
    int bytes() const {
        int count = 0;
        while (count < 8 && bits_ >> (8 * count)) ++count;
        return count;
    }
    void write(ByteWriter& out, int bytes) const { out.fixed(bits_, bytes); }
    void read(ByteReader& in, int bytes) { bits_ = in.fixed(bytes); }

   private:
    uint64_t bits_ = 0;
};

uint32_t most_common_time(const ReadingRecord& reading) {
    uint32_t common = 0;
    int most = 0;
    for (int i = 0; i < reading.panel_count; ++i) {
        const uint32_t time = reading.panels[i].measured;
        int same = 0;
        for (int j = 0; j < reading.panel_count; ++j) same += reading.panels[j].measured == time;
        if (same > most) {
            most = same;
            common = time;
        }
    }
    return common;
}

uint8_t incomplete(const PanelSample& panel, uint32_t common_time) {
    uint8_t flags = 0;
    if (!panel.power_kw) flags |= kNoPower;
    if (!panel.lifetime_kwh) flags |= kNoLifetime;
    if (!panel.temp_c10) flags |= kNoTemperature;
    if (!panel.dc_volts10) flags |= kNoVolts;
    if (panel.measured != common_time) flags |= kOwnTime;
    return flags;
}

void write_panels(ByteWriter& out, const ReadingRecord& reading, const SectorValues& previous,
                  uint32_t common_time, const PanelSet& flagged) {
    PanelSet reporting;
    for (int i = 0; i < reading.panel_count; ++i) reporting.add(reading.panels[i].id);
    out.signed_varint(int64_t{common_time} - reading.polled);
    out.fixed(reporting.bytes(), 1);
    reporting.write(out, reporting.bytes());
    if (!flagged.empty()) flagged.write(out, reporting.bytes());
    for (int i = 0; i < reading.panel_count; ++i) {
        const PanelSample& panel = reading.panels[i];
        const auto& before = previous.panels[panel.id];
        if (flagged.has(panel.id)) out.fixed(incomplete(panel, common_time), 1);
        if (panel.measured != common_time) out.signed_varint(int64_t{panel.measured} - common_time);
        if (panel.power_kw) out.signed_varint(*panel.power_kw / kPanelPowerStep);
        if (panel.lifetime_kwh) {
            out.signed_varint((*panel.lifetime_kwh - before.lifetime_kwh) / kPanelEnergyStep);
        }
        if (panel.temp_c10) out.signed_varint(*panel.temp_c10 - before.temp_c10);
        if (panel.dc_volts10) out.signed_varint(*panel.dc_volts10 - before.dc_volts10);
    }
}

bool read_panels(ByteReader& in, uint8_t version, bool some_flagged, SectorValues& previous,
                 ReadingRecord& reading) {
    const int32_t power_step = version == 1 ? 1 : kPanelPowerStep;
    const Micro energy_step = version == 1 ? 1 : kPanelEnergyStep;
    const auto common_time = static_cast<uint32_t>(in.difference(reading.polled, 0, kMaxTime));
    const auto bytes = static_cast<int>(in.fixed(1));
    if (bytes > 8) return false;
    PanelSet reporting, flagged;
    reporting.read(in, bytes);
    if (some_flagged) flagged.read(in, bytes);
    for (int id = 0; id < kMaxPanels; ++id) {
        if (!reporting.has(id)) continue;
        PanelSample& panel = reading.panels[reading.panel_count++];
        auto& before = previous.panels[id];
        const auto missing = static_cast<uint8_t>(flagged.has(id) ? in.fixed(1) : 0);
        panel = PanelSample{};
        panel.id = static_cast<uint8_t>(id);
        panel.measured =
            missing & kOwnTime ? static_cast<uint32_t>(in.difference(common_time, 0, kMaxTime)) : common_time;
        if (!(missing & kNoPower))
            panel.power_kw = static_cast<int32_t>(
                in.difference(0, INT32_MIN / power_step, INT32_MAX / power_step) * power_step);
        if (!(missing & kNoLifetime)) {
            constexpr Micro kMost = kMaxStored;
            before.lifetime_kwh = in.difference(before.lifetime_kwh / energy_step, -kMost / energy_step,
                                                kMost / energy_step) * energy_step;
            panel.lifetime_kwh = before.lifetime_kwh;
        }
        if (!(missing & kNoTemperature)) {
            before.temp_c10 = static_cast<int16_t>(in.difference(before.temp_c10, INT16_MIN, INT16_MAX));
            panel.temp_c10 = before.temp_c10;
        }
        if (!(missing & kNoVolts)) {
            before.dc_volts10 = static_cast<uint16_t>(in.difference(before.dc_volts10, 0, UINT16_MAX));
            panel.dc_volts10 = before.dc_volts10;
        }
    }
    return true;
}

/// Turns energies into whole Wh. It rounds their sum so far, so the error of a sum never grows with its parts.
class WattHours {
   public:
    int64_t next(Micro energy) {
        exact_ += energy;
        const int64_t before = given_;
        given_ = divide_rounded(exact_, kWattHour);
        return given_ - before;
    }

   private:
    Micro exact_ = 0;
    int64_t given_ = 0;
};

/// Gives what rounding left over of a day's total to the hour with the most of it.
void give_rest(HourRecord (&hours)[25], Micro HourRecord::* part, Micro total) {
    HourRecord* most = hours;
    for (HourRecord& hour : hours) {
        total -= hour.*part;
        if (hour.*part > most->*part) most = &hour;
    }
    most->*part += total;
}

uint8_t stored_flags(const HourRecord& hour) {
    constexpr uint8_t kAll = kHourSolar | kHourHome | kHourGrid;
    const bool derived = (hour.flags & kAll) == kAll && hour.grid == hour.home - hour.solar;
    HourRecord without = hour;
    without.flags &= static_cast<uint8_t>(~kHourMetered);
    const std::optional<Micro> grid = metered_grid(without);
    const uint8_t flags = grid && std::abs(*grid - hour.metered) <= kSameGrid ? without.flags : hour.flags;
    return derived ? flags | kHourGridDerived : flags;
}

void write_panel_days(ByteWriter& out, const PanelDayRecord (&panels)[kMaxPanels]) {
    PanelSet reported, estimated, unknown;
    for (int id = 0; id < kMaxPanels; ++id) {
        if (!panels[id].reported) continue;
        reported.add(id);
        if (panels[id].estimated) estimated.add(id);
        if (!panels[id].known) unknown.add(id);
    }
    out.fixed(reported.bytes(), 1);
    reported.write(out, reported.bytes());
    out.fixed((estimated.empty() ? 0 : kEstimatedPanels) | (unknown.empty() ? 0 : kUnknownPanels), 1);
    if (!estimated.empty()) estimated.write(out, reported.bytes());
    if (!unknown.empty()) unknown.write(out, reported.bytes());
    uint32_t energies[kMaxPanels];
    int count = 0;
    uint32_t used = 0;
    WattHours watt_hours;
    for (const PanelDayRecord& panel : panels) {
        if (!panel.reported || !panel.known) continue;
        used |= energies[count++] = static_cast<uint32_t>(watt_hours.next(panel.energy));
    }
    int bits = 0;
    while (used >> bits) ++bits;
    out.fixed(static_cast<uint64_t>(bits), 1);
    uint64_t waiting = 0;
    int waiting_bits = 0;
    for (int i = 0; i < count; ++i) {
        waiting |= uint64_t{energies[i]} << waiting_bits;
        for (waiting_bits += bits; waiting_bits >= 8; waiting_bits -= 8) {
            out.fixed(waiting, 1);
            waiting >>= 8;
        }
    }
    if (waiting_bits) out.fixed(waiting, 1);
}

bool read_panel_days(ByteReader& in, uint8_t version, PanelDayRecord (&panels)[kMaxPanels]) {
    const auto bytes = static_cast<int>(in.fixed(1));
    if (bytes > 8) return false;
    PanelSet reported, estimated, unknown;
    reported.read(in, bytes);
    const uint64_t maps = in.fixed(1);
    if (maps & kEstimatedPanels) estimated.read(in, bytes);
    if (maps & kUnknownPanels) unknown.read(in, bytes);
    for (int id = 0; id < kMaxPanels; ++id) {
        panels[id].reported = reported.has(id);
        panels[id].known = panels[id].reported && !unknown.has(id);
        panels[id].estimated = panels[id].reported && estimated.has(id);
    }
    if (version == 1) {
        int32_t before = 0;
        for (PanelDayRecord& panel : panels) {
            if (!panel.known) continue;
            before = panel.energy = static_cast<int32_t>(in.difference(before, INT32_MIN, INT32_MAX));
        }
        return true;
    }
    const auto bits = static_cast<int>(in.fixed(1));
    if (bits > kMaxEnergyBits) return false;
    uint64_t waiting = 0;
    int waiting_bits = 0;
    for (PanelDayRecord& panel : panels) {
        if (!panel.known) continue;
        for (; waiting_bits < bits; waiting_bits += 8) waiting |= in.fixed(1) << waiting_bits;
        panel.energy = static_cast<int32_t>((waiting & ((uint64_t{1} << bits) - 1)) * kWattHour);
        waiting >>= bits;
        waiting_bits -= bits;
    }
    return true;
}

}

size_t encode_reading(const ReadingRecord& reading, SectorValues& previous, uint8_t* out, size_t room) {
    const SiteReading site = reading.site.value_or(SiteReading{});
    const std::optional<Micro> powers[] = {site.solar_kw, site.grid_kw, site.home_kw};
    const std::optional<Micro> counters[] = {site.solar_kwh, site.grid_kwh, site.home_kwh};
    const uint32_t common_time = most_common_time(reading);
    PanelSet flagged;
    for (int i = 0; i < reading.panel_count; ++i) {
        if (incomplete(reading.panels[i], common_time)) flagged.add(reading.panels[i].id);
    }
    uint8_t flags = site.source == Source::kMeters ? kFromMeters : 0;
    if (reading.site) flags |= kHasSite;
    if (site.pvs_time) flags |= kHasPvsTime;
    if (reading.panel_count) flags |= kHasPanels;
    if (!flagged.empty()) flags |= kSomeIncomplete;
    uint8_t present = 0;
    for (int i = 0; i < 3; ++i) present |= (powers[i] ? 1 << i : 0) | (counters[i] ? 8 << i : 0);

    ByteWriter writer(out, room);
    writer.fixed(reading.polled, 4);
    writer.fixed(flags, 1);
    writer.fixed(present, 1);
    if (site.pvs_time) writer.signed_varint(*site.pvs_time - reading.polled);
    for (const auto& power : powers) {
        if (power) writer.signed_varint(*power);
    }
    for (int i = 0; i < 3; ++i) {
        if (counters[i]) writer.signed_varint(*counters[i] - previous.site_kwh[i]);
    }
    if (reading.panel_count) write_panels(writer, reading, previous, common_time, flagged);
    if (!writer.size()) return 0;

    for (int i = 0; i < 3; ++i) previous.site_kwh[i] = counters[i].value_or(previous.site_kwh[i]);
    for (int i = 0; i < reading.panel_count; ++i) {
        const PanelSample& panel = reading.panels[i];
        auto& before = previous.panels[panel.id];
        before.lifetime_kwh = panel.lifetime_kwh.value_or(before.lifetime_kwh);
        before.temp_c10 = panel.temp_c10.value_or(before.temp_c10);
        before.dc_volts10 = panel.dc_volts10.value_or(before.dc_volts10);
    }
    return writer.size();
}

bool decode_reading(const uint8_t* payload, size_t size, uint8_t version, SectorValues& previous,
                    ReadingRecord& reading) {
    if (version < 1 || version > kReadingVersion) return false;
    ByteReader in(payload, size);
    reading.polled = static_cast<uint32_t>(in.fixed(4));
    reading.site.reset();
    reading.panel_count = 0;
    const uint64_t flags = in.fixed(1);
    const uint64_t present = in.fixed(1);
    SiteReading site;
    std::optional<Micro>* const powers[] = {&site.solar_kw, &site.grid_kw, &site.home_kw};
    std::optional<Micro>* const counters[] = {&site.solar_kwh, &site.grid_kwh, &site.home_kwh};
    if (flags & kFromMeters) site.source = Source::kMeters;
    if (flags & kHasPvsTime) site.pvs_time = in.difference(reading.polled, 0, kMaxTime);
    for (int i = 0; i < 3; ++i) {
        if (present >> i & 1) *powers[i] = in.difference(0, -kMaxStored, kMaxStored);
    }
    for (int i = 0; i < 3; ++i) {
        if (!(present >> (3 + i) & 1)) continue;
        previous.site_kwh[i] = in.difference(previous.site_kwh[i], -kMaxStored, kMaxStored);
        *counters[i] = previous.site_kwh[i];
    }
    if (flags & kHasSite) reading.site = site;
    if (flags & kHasPanels && !read_panels(in, version, flags & kSomeIncomplete, previous, reading)) return false;
    return in.done();
}

size_t encode_day(const DayRecord& day, uint8_t* out, size_t room) {
    const DayTotals& totals = day.totals;
    const uint8_t first_flags = stored_flags(day.hours[0]);
    uint8_t flags = totals.flags & ~(DayTotals::kMixedHours | DayTotals::kPanels);
    for (int i = 1; i < totals.hours; ++i) {
        if (stored_flags(day.hours[i]) != first_flags) flags |= DayTotals::kMixedHours;
    }
    for (const PanelDayRecord& panel : day.panels) {
        if (panel.reported) flags |= DayTotals::kPanels;
    }
    ByteWriter writer(out, room);
    writer.fixed(totals.start, 4);
    writer.fixed(totals.hours, 1);
    writer.fixed(totals.full_hours, 1);
    writer.fixed(flags, 1);
    for (Micro sum : {totals.solar, totals.home, totals.grid}) {
        writer.fixed(static_cast<uint64_t>(std::clamp(sum, -kMaxDay, kMaxDay)), 5);
    }
    writer.fixed(totals.top_hour, 4);
    writer.fixed(totals.top_power, 4);
    writer.fixed(totals.top_panel, 4);
    writer.fixed(totals.readings, 2);

    const bool mixed = flags & DayTotals::kMixedHours;
    for (int i = 0; i < (mixed ? totals.hours : 1); ++i) writer.fixed(stored_flags(day.hours[i]), 1);
    WattHours solar, home, grid, metered;
    for (int i = 0; i < totals.hours; ++i) {
        const HourRecord& hour = day.hours[i];
        const uint8_t has = stored_flags(hour);
        if (has & kHourSolar) writer.varint(static_cast<uint64_t>(solar.next(hour.solar)));
        if (has & kHourHome) writer.varint(static_cast<uint64_t>(home.next(hour.home)));
        if (has & kHourGrid && !(has & kHourGridDerived)) writer.signed_varint(grid.next(hour.grid));
        if (has & kHourMetered) writer.signed_varint(metered.next(hour.metered));
    }
    if (flags & DayTotals::kPanels) write_panel_days(writer, day.panels);
    return writer.size();
}

std::optional<Micro> metered_grid(const HourRecord& hour) {
    constexpr uint8_t kWhole = kHourGrid | kHourFull;
    if (hour.flags & kHourMetered) return hour.metered;
    return (hour.flags & (kWhole | kHourEstimated)) == kWhole ? std::optional(hour.grid) : std::nullopt;
}

std::optional<DayTotals> decode_totals(const uint8_t* payload, size_t size, uint8_t version) {
    if (version < 1 || version > kDayVersion || size < kTotalsBytes[version]) return std::nullopt;
    const bool first = version == 1;
    ByteReader in(payload, size);
    DayTotals totals;
    totals.start = static_cast<uint32_t>(in.fixed(4));
    totals.hours = static_cast<uint8_t>(in.fixed(1));
    totals.full_hours = static_cast<uint8_t>(in.fixed(1));
    totals.flags = static_cast<uint8_t>(in.fixed(first ? 2 : 1));
    totals.solar = in.fixed_signed(5);
    totals.home = in.fixed_signed(5);
    totals.grid = in.fixed_signed(5);
    if (first) in.take(1);
    totals.top_hour = static_cast<uint32_t>(in.fixed(4));
    totals.top_power = static_cast<uint32_t>(in.fixed(4));
    totals.top_panel = static_cast<uint32_t>(in.fixed(4));
    totals.readings = static_cast<uint16_t>(in.fixed(first ? 4 : 2));
    if (totals.hours < 23 || totals.hours > 25) return std::nullopt;
    return totals;
}

bool decode_day(const uint8_t* payload, size_t size, uint8_t version, DayRecord& day) {
    const std::optional<DayTotals> totals = decode_totals(payload, size, version);
    if (!totals) return false;
    day.totals = *totals;
    std::fill(std::begin(day.hours), std::end(day.hours), HourRecord{});
    std::fill(std::begin(day.panels), std::end(day.panels), PanelDayRecord{});
    ByteReader in(payload, size);
    in.take(kTotalsBytes[version]);
    const int hours = totals->hours;
    const Micro unit = version == 1 ? 1 : kWattHour;
    const bool mixed = totals->flags & DayTotals::kMixedHours;
    const auto first_flags = static_cast<uint8_t>(in.fixed(1));
    for (int i = 0; i < hours; ++i) {
        day.hours[i].flags = mixed && i > 0 ? static_cast<uint8_t>(in.fixed(1)) : first_flags;
    }
    for (int i = 0; i < hours; ++i) {
        HourRecord& hour = day.hours[i];
        if (hour.flags & kHourSolar) hour.solar = in.varint(kMaxStored / unit) * unit;
        if (hour.flags & kHourHome) hour.home = in.varint(kMaxStored / unit) * unit;
        if (hour.flags & kHourGrid && !(hour.flags & kHourGridDerived)) {
            hour.grid = in.difference(0, -kMaxStored / unit, kMaxStored / unit) * unit;
        }
        if (hour.flags & kHourMetered) {
            hour.metered = in.difference(0, -kMaxStored / unit, kMaxStored / unit) * unit;
        }
    }
    give_rest(day.hours, &HourRecord::solar, totals->solar);
    give_rest(day.hours, &HourRecord::home, totals->home);
    for (HourRecord& hour : day.hours) {
        if (hour.flags & kHourGridDerived) hour.grid = hour.home - hour.solar;
    }
    if (totals->flags & DayTotals::kPanels && !read_panel_days(in, version, day.panels)) return false;
    return in.done();
}

}
