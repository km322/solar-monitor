#include <cstring>
#include <random>

#include "expect.hpp"
#include "solar/records.hpp"

using namespace solar;

namespace {

std::minstd_rand g_random(7);

bool chance(int percent) { return static_cast<int>(g_random() % 100) < percent; }

int64_t between(int64_t lowest, int64_t highest) {
    const uint64_t raw = uint64_t{g_random()} << 31 | g_random();
    return lowest + static_cast<int64_t>(raw % static_cast<uint64_t>(highest - lowest + 1));
}

std::optional<Micro> maybe(int64_t lowest, int64_t highest) {
    if (chance(20)) return std::nullopt;
    return between(lowest, highest);
}

ReadingRecord random_reading() {
    ReadingRecord reading;
    reading.polled = static_cast<uint32_t>(between(1'700'000'000, 2'000'000'000));
    if (chance(90)) {
        SiteReading site;
        site.source = chance(50) ? Source::kMeters : Source::kLivedata;
        if (chance(80)) site.pvs_time = between(0, UINT32_MAX);
        for (auto* value : {&site.solar_kw, &site.grid_kw, &site.home_kw})
            *value = maybe(-20 * kOne, 20 * kOne);
        for (auto* value : {&site.solar_kwh, &site.grid_kwh, &site.home_kwh})
            *value = maybe(-kMaxStored, kMaxStored);
        reading.site = site;
    }
    const int present = static_cast<int>(g_random() % 101);
    for (int id = 0; id < kMaxPanels; ++id) {
        if (!chance(present)) continue;
        PanelSample& panel = reading.panels[reading.panel_count++];
        panel.id = static_cast<uint8_t>(id);
        panel.measured = chance(80) ? reading.polled - 45 : static_cast<uint32_t>(between(0, UINT32_MAX));
        if (chance(90)) panel.power_kw = static_cast<int32_t>(between(INT32_MIN, INT32_MAX));
        if (chance(90)) panel.lifetime_kwh = between(-kMaxStored, kMaxStored);
        if (chance(90)) panel.temp_c10 = static_cast<int16_t>(between(INT16_MIN, INT16_MAX));
        if (chance(90)) panel.dc_volts10 = static_cast<uint16_t>(between(0, UINT16_MAX));
    }
    return reading;
}

void expect_same(const ReadingRecord& a, const ReadingRecord& b) {
    EXPECT(a.polled == b.polled && a.site.has_value() == b.site.has_value() && a.panel_count == b.panel_count);
    if (a.site) {
        EXPECT(a.site->source == b.site->source && a.site->pvs_time == b.site->pvs_time);
        EXPECT(a.site->solar_kw == b.site->solar_kw && a.site->solar_kwh == b.site->solar_kwh);
        EXPECT(a.site->grid_kw == b.site->grid_kw && a.site->grid_kwh == b.site->grid_kwh);
        EXPECT(a.site->home_kw == b.site->home_kw && a.site->home_kwh == b.site->home_kwh);
    }
    for (int i = 0; i < a.panel_count; ++i) {
        const PanelSample& x = a.panels[i];
        const PanelSample& y = b.panels[i];
        EXPECT(x.id == y.id && x.measured == y.measured && x.power_kw == y.power_kw);
        EXPECT(x.lifetime_kwh == y.lifetime_kwh && x.temp_c10 == y.temp_c10 && x.dc_volts10 == y.dc_volts10);
    }
}

void test_reading_bytes() {
    ReadingRecord reading;
    reading.polled = 0x01020304;
    reading.site =
        SiteReading{Source::kLivedata, 0x01020301, 64, std::nullopt, -1, 300, std::nullopt, std::nullopt};
    reading.panel_count = 2;
    reading.panels[0] = {1, 0x01020300, 5, 1000, 200, 500};
    reading.panels[1] = {9, 0x01020300, std::nullopt, 7, -1, 0};
    SectorValues previous;
    previous.site_kwh[0] = 299;
    uint8_t out[64];
    const uint8_t expected[] = {4, 3, 2, 1,  30,   13,   5,    0x80, 1,    1, 2, 7,  2, 2,
                                2, 0, 2, 10, 0xD0, 0x0F, 0x90, 3,    0xE8, 7, 1, 14, 1, 0};
    EXPECT(encode_reading(reading, previous, out, sizeof out) == sizeof expected);
    EXPECT(std::memcmp(out, expected, sizeof expected) == 0);
}

void test_reading_round_trips() {
    static uint8_t out[4096];
    SectorValues writing, reading;
    for (int i = 0; i < 3'000; ++i) {
        const ReadingRecord record = random_reading();
        const size_t size = encode_reading(record, writing, out, sizeof out);
        EXPECT(size > 0 && encode_reading(record, writing, out + size, 5) == 0);
        ReadingRecord decoded;
        EXPECT(decode_reading(out, size, reading, decoded));
        expect_same(record, decoded);
        SectorValues lost = reading;
        EXPECT(!decode_reading(out, size - 1, lost, decoded));
    }
}

DayRecord random_day() {
    constexpr uint8_t kStored = kHourSolar | kHourHome | kHourGrid | kHourEstimated | kHourFull;
    DayRecord day;
    DayTotals& totals = day.totals;
    totals.start = static_cast<uint32_t>(between(1, UINT32_MAX));
    totals.hours = static_cast<uint8_t>(between(23, 25));
    totals.full_hours = static_cast<uint8_t>(between(0, 25));
    totals.flags = DayTotals::kSolar | DayTotals::kTopHour;
    totals.solar = between(0, 500 * kOne);
    totals.home = between(0, 500'000 * kOne);
    totals.grid = between(-500'000 * kOne, 500 * kOne);
    totals.top_hour = static_cast<uint32_t>(between(0, UINT32_MAX));
    totals.top_power = static_cast<uint32_t>(between(0, UINT32_MAX));
    totals.top_panel = static_cast<uint32_t>(between(0, UINT32_MAX));
    totals.readings = static_cast<uint16_t>(between(0, UINT16_MAX));
    const bool same_flags = chance(30);
    for (int i = 0; i < totals.hours; ++i) {
        HourRecord& hour = day.hours[i];
        hour.flags = same_flags ? kHourSolar | kHourHome | kHourGrid : g_random() & kStored;
        if (hour.flags & kHourSolar) hour.solar = between(0, 100 * kOne);
        if (hour.flags & kHourHome) hour.home = between(0, 100 * kOne);
        if (hour.flags & kHourGrid) hour.grid = chance(70) ? hour.home - hour.solar : between(-kOne, kOne);
    }
    for (PanelDayRecord& panel : day.panels) {
        panel.reported = chance(70);
        panel.known = panel.reported && chance(90);
        panel.estimated = panel.reported && chance(10);
        if (panel.known) panel.energy = static_cast<int32_t>(between(0, 3 * kOne));
    }
    return day;
}

void test_day_round_trips() {
    for (int i = 0; i < 3'000; ++i) {
        const DayRecord day = random_day();
        uint8_t out[2048];
        const size_t size = encode_day(day, out, sizeof out);
        EXPECT(size > 0 && encode_day(day, out + size, size - 1) == 0);
        DayRecord decoded;
        EXPECT(decode_day(out, size, decoded) && !decode_day(out, size - 1, decoded));
        EXPECT(decode_day(out, size, decoded));
        const DayTotals& a = day.totals;
        const DayTotals b = decode_totals(out);
        EXPECT(a.start == b.start && a.hours == b.hours && a.full_hours == b.full_hours &&
               a.readings == b.readings);
        EXPECT(a.solar == b.solar && a.home == b.home && a.grid == b.grid);
        EXPECT(a.top_hour == b.top_hour && a.top_power == b.top_power && a.top_panel == b.top_panel);
        EXPECT((b.flags & ~(DayTotals::kMixedHours | DayTotals::kPanels)) == a.flags);
        for (int h = 0; h < 25; ++h) {
            const HourRecord& x = day.hours[h];
            const HourRecord& y = decoded.hours[h];
            EXPECT(x.solar == y.solar && x.home == y.home && x.grid == y.grid);
            EXPECT(x.flags == (y.flags & ~kHourGridDerived));
        }
        for (int id = 0; id < kMaxPanels; ++id) {
            const PanelDayRecord& x = day.panels[id];
            const PanelDayRecord& y = decoded.panels[id];
            EXPECT(x.energy == y.energy && x.reported == y.reported && x.known == y.known);
            EXPECT(x.estimated == y.estimated);
        }
    }
}

/// Random bytes, and valid payloads with some of theirs changed.
void test_garbage() {
    static uint8_t bytes[2048];
    for (int i = 0; i < 100'000; ++i) {
        SectorValues previous;
        size_t size = g_random() % 600;
        if (i % 4 == 0) {
            for (size_t j = 0; j < size; ++j) bytes[j] = static_cast<uint8_t>(g_random());
        } else {
            size = i % 2 ? encode_day(random_day(), bytes, sizeof bytes)
                         : encode_reading(random_reading(), previous, bytes, sizeof bytes);
            for (int j = 0; j < i % 5; ++j) bytes[g_random() % size] = static_cast<uint8_t>(g_random());
        }
        ReadingRecord reading;
        previous = SectorValues{};
        if (decode_reading(bytes, size, previous, reading)) EXPECT(reading.panel_count <= kMaxPanels);
        DayRecord day;
        if (decode_day(bytes, size, day)) EXPECT(day.totals.hours <= 25);
    }
}

}

int main() {
    test_reading_bytes();
    test_reading_round_trips();
    test_day_round_trips();
    test_garbage();
}
