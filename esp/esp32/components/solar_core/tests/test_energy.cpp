#include <vector>

#include "expect.hpp"
#include "solar/energy.hpp"

using namespace solar;

namespace {

const TimeZone& zone() { return *TimeZone::find("America/Los_Angeles"); }

/// That many real hours, minutes and 45 seconds after the local midnight.
uint32_t at(Date date, int hours, int minutes) {
    return static_cast<uint32_t>(zone().midnight(date) + hours * 3600 + minutes * 60 + 45);
}

Micro kwh(double value) { return static_cast<Micro>(value * 1e6 + 0.5); }

/// An engine with everything it was given and the days it handed over.
class Meter final : DaySink {
   public:
    Meter() { engine_.begin(0); }

    void read(uint32_t time, double solar, double home, Source source = Source::kLivedata) {
        read(time, solar, home, home - solar, source);
    }
    void read(uint32_t time, double solar, double home, double grid, Source source = Source::kLivedata) {
        ReadingRecord reading;
        reading.site = SiteReading{};
        reading.site->source = source;
        reading.site->solar_kw = kOne;
        reading.site->solar_kwh = kwh(solar);
        reading.site->home_kwh = kwh(home);
        reading.site->grid_kwh = kwh(grid + 50'000);
        reading.polled = time;
        add(reading);
    }
    void read_panel(uint32_t time, double lifetime) {
        ReadingRecord reading;
        reading.polled = time;
        reading.panel_count = 1;
        reading.panels[0].measured = time;
        reading.panels[0].power_kw = 300'000;
        reading.panels[0].lifetime_kwh = kwh(lifetime);
        add(reading);
    }
    void add(const ReadingRecord& reading) {
        engine_.add(reading, *this, scratch_);
        engine_.update();
    }

    DayRecord day(Date date) const {
        const auto start = static_cast<uint32_t>(zone().midnight(date));
        for (const DayRecord& day : closed) {
            if (day.totals.start == start) return day;
        }
        DayRecord day;
        for (int i : {0, 1}) {
            if (engine_.open_day(i, day) && day.totals.start == start) return day;
        }
        return DayRecord{};
    }
    /// The hour that starts so many real hours after the local midnight.
    HourRecord hour(Date date, int hours) const { return day(date).hours[hours]; }
    bool made_energy() const { return engine_.made_energy(0); }
    std::optional<uint32_t> producing_since(Time now) const { return engine_.producing_since(now); }

    std::vector<DayRecord> closed;

   private:
    void on_day_over(const DayRecord& day) override { closed.push_back(day); }

    EnergyEngine engine_{zone()};
    DayRecord scratch_;
};

bool estimated(const HourRecord& hour) { return hour.flags & kHourEstimated; }
bool full(const HourRecord& hour) { return hour.flags & kHourFull; }

constexpr Date kMonday{2026, 11, 9};
constexpr Date kTuesday{2026, 11, 10};

void test_restart_over_midnight() {
    Meter meter;
    meter.read(at(kMonday, 23, 45), 5000, 9000);
    meter.read(at(kMonday, 23, 50), 5000, 9000.1);
    meter.read(at(kTuesday, 0, 10), 5000, 9000.5);
    meter.read(at(kTuesday, 0, 15), 5000, 9000.6);
    const HourRecord before = meter.hour(kMonday, 23);
    const HourRecord after = meter.hour(kTuesday, 0);
    EXPECT(before.home == kwh(0.285) && before.grid == kwh(0.285) && !estimated(before));
    EXPECT(after.home == kwh(0.315) && after.grid == kwh(0.315) && !estimated(after));
}

void test_outage_over_midnight() {
    Meter meter;
    meter.read(at(kMonday, 23, 35), 5000, 9000);
    meter.read(at(kMonday, 23, 40), 5000, 9000.1);
    meter.read(at(kTuesday, 6, 10), 5000, 9003.9);
    meter.read(at(kTuesday, 6, 15), 5000.01, 9004);
    EXPECT(meter.closed.size() == 1 && meter.closed[0].totals.home == kwh(0.1));
    EXPECT(meter.hour(kTuesday, 6).home == kwh(3.9) && estimated(meter.hour(kTuesday, 6)));
    EXPECT(meter.hour(kTuesday, 6).grid == kwh(3.89));
    EXPECT(meter.day(kTuesday).totals.home == kwh(3.9));
    EXPECT(meter.day(kMonday).totals.full_hours == 0 && meter.day(kTuesday).totals.full_hours == 0);
}

void test_clocks_forward() {
    constexpr Date day{2026, 3, 8};
    Meter meter;
    for (int minute = 0; minute <= 23 * 60; minute += 15) {
        const double extra = minute >= 2 * 60 ? 0.2 : 0;
        meter.read(at(day, 0, minute) - 45, 5000, 9000 + extra);
    }
    EXPECT(meter.day(day).totals.hours == 23 && meter.day(day).totals.full_hours == 23);

    Meter change;
    change.read(at(day, 1, 45), 5000, 9000);
    change.read(at(day, 1, 50), 5000, 9000.1);
    change.read(at(day, 2, 5), 5000, 9000.4);
    change.read(at(day, 2, 10), 5000, 9000.5);
    EXPECT(zone().local(at(day, 2, 5)).hour == 3);
    EXPECT(change.hour(day, 1).home == kwh(0.1 + 0.3 * 555 / 900) && !estimated(change.hour(day, 1)));
    EXPECT(change.hour(day, 2).home == kwh(0.1 + 0.3 * 345 / 900) && !estimated(change.hour(day, 2)));
}

void test_clocks_back() {
    constexpr Date day{2026, 11, 1};
    Meter meter;
    meter.read(at(day, 0, 55), 5000, 9000);
    meter.read(at(day, 1, 0), 5000, 9000.1);
    meter.read(at(day, 1, 55), 5000, 9001.2);
    meter.read(at(day, 2, 0), 5000, 9001.3);
    meter.read(at(day, 2, 5), 5000, 9001.4);
    meter.read(at(day, 3, 0), 5000, 9002.5);
    EXPECT(zone().local(at(day, 1, 0)).hour == 1 && zone().local(at(day, 2, 0)).hour == 1);
    EXPECT(meter.day(day).totals.hours == 25);
    EXPECT(meter.hour(day, 1).home == kwh(1.1 + 0.015 + 0.085));
    EXPECT(meter.hour(day, 2).home == kwh(0.015 + 0.1));
    EXPECT(meter.hour(day, 3).home == kwh(1.1));
}

void test_reset() {
    Meter meter;
    meter.read(at(kMonday, 12, 55), 23000.1, 31000);
    meter.read(at(kMonday, 13, 0), 23000.5, 31000.1);
    meter.read(at(kMonday, 13, 5), 0.02, 31000.2);
    meter.read(at(kMonday, 13, 10), 0.42, 31000.3);
    meter.read(at(kMonday, 13, 15), 0.82, 31000.4);
    const HourRecord hour = meter.hour(kMonday, 13);
    EXPECT(hour.solar == kwh(0.06) + kwh(0.8) && hour.home == kwh(0.015) + kwh(0.3));
    EXPECT(hour.grid == hour.home - kwh(0.1) - hour.solar);
    EXPECT(hour.covered == 45 + 600 && !full(hour) && !estimated(hour));
}

void test_one_bad_read() {
    Meter meter;
    meter.read(at(kMonday, 12, 55), 23000.1, 31000);
    meter.read(at(kMonday, 13, 0), 23000.5, 31000.1);
    meter.read(at(kMonday, 13, 5), 0, 31000.2, 7999.3);
    EXPECT(meter.hour(kMonday, 13).solar == kwh(0.06));
    meter.read(at(kMonday, 13, 10), 23001.3, 31000.3);
    EXPECT(meter.hour(kMonday, 13).solar == kwh(0.86) && meter.hour(kMonday, 13).covered == 645);
    for (int minute = 15; minute <= 60; minute += 5) meter.read(at(kMonday, 13, minute), 23001.3, 31000.3);
    const HourRecord hour = meter.hour(kMonday, 13);
    EXPECT(hour.solar == kwh(0.86) && hour.home == kwh(0.215) && full(hour) && !estimated(hour));
    EXPECT(hour.grid == hour.home - hour.solar);
}

void test_bad_reads_for_longer_than_the_window() {
    Meter meter;
    meter.read(at(kMonday, 9, 0), 23000, 31000);
    for (int minute = 5; minute <= 200; minute += 5) meter.read(at(kMonday, 9, minute), 0, 31000);
    meter.read(at(kMonday, 12, 25), 23001, 31000);
    EXPECT(meter.day(kMonday).totals.solar == 0 && meter.day(kMonday).totals.home == 0);
}

/// A counter's first reading that is below a tenth of the next one is no baseline.
void test_bad_first_reading() {
    Meter meter;
    meter.read(at(kMonday, 8, 0), 0, 0);
    meter.read(at(kMonday, 9, 0), 5, 6);
    meter.read(at(kMonday, 9, 5), 5.1, 6.2);
    EXPECT(meter.day(kMonday).totals.solar == kwh(0.1) && meter.day(kMonday).totals.home == kwh(0.2));

    Meter new_house;
    new_house.read(at(kMonday, 8, 0), 0.6, 0);
    new_house.read(at(kMonday, 9, 0), 5, 0.9);
    EXPECT(new_house.day(kMonday).totals.solar == kwh(4.4) && new_house.day(kMonday).totals.home == kwh(0.9));

    Meter panel;
    panel.read_panel(at(kMonday, 2, 0), 0);
    panel.read_panel(at(kMonday, 9, 0), 5);
    EXPECT(!panel.day(kMonday).panels[0].known);
    panel.read_panel(at(kMonday, 9, 5), 5.02);
    EXPECT(panel.day(kMonday).panels[0].energy == kwh(0.02));
}

void test_change_of_source() {
    Meter meter;
    meter.read(at(kMonday, 9, 0), 23000, 31000);
    meter.read(at(kMonday, 9, 55), 23001, 31001);
    meter.read(at(kMonday, 11, 5), 100, 200, Source::kMeters);
    meter.read(at(kMonday, 11, 10), 100.1, 200.2, Source::kMeters);
    EXPECT(!estimated(meter.hour(kMonday, 8)) && !estimated(meter.hour(kMonday, 12)));
    for (int hour : {9, 10, 11}) EXPECT(estimated(meter.hour(kMonday, hour)));
    EXPECT(meter.day(kMonday).totals.solar == kwh(1.1) && meter.day(kMonday).totals.home == kwh(1.2));
}

void test_impossible_jump() {
    Meter meter;
    meter.read(at(kMonday, 9, 0), 23000, 31000);
    meter.read(at(kMonday, 9, 5), 23008.4, 31008.3);
    EXPECT(meter.day(kMonday).totals.solar == 0 && meter.day(kMonday).totals.home == kwh(8.3));
    meter.read(at(kMonday, 9, 10), 23008.395, 31008.3);
    EXPECT(meter.day(kMonday).totals.solar == 0 && meter.hour(kMonday, 9).covered == 300);
}

void test_days_are_handed_over_after_three_hours() {
    Meter meter;
    for (int minute = 0; minute < 3 * 24 * 60; minute += 20) {
        meter.read(at(kMonday, 0, minute), 23000 + minute * 0.001, 31000 + minute * 0.002);
        const int over = minute < 27 * 60 ? 0 : minute < 51 * 60 ? 1 : 2;
        EXPECT(static_cast<int>(meter.closed.size()) == over);
    }
    EXPECT(meter.closed[1].totals.solar == kwh(1.44) && meter.closed[1].totals.home == kwh(2.88));
    EXPECT(meter.closed[1].totals.grid == kwh(1.44) && meter.closed[1].totals.full_hours == 24);
    EXPECT(meter.closed[1].totals.readings == 72 && meter.closed[1].totals.top_hour == kwh(0.12));
    EXPECT(meter.closed[0].totals.full_hours == 23);
}

/// The PVS goes away while the day before is still open, and comes back days later.
void test_outage_while_two_days_are_open() {
    Meter meter;
    meter.read(at(kMonday, 23, 50), 5000, 9000);
    meter.read(at(kTuesday, 0, 5), 5000, 9000.3);
    meter.read_panel(at(add_days(kMonday, -1), 12, 0), 500);
    EXPECT(meter.closed.empty());
    meter.read(at(add_days(kMonday, 5), 12, 0), 5010, 9020);
    EXPECT(meter.closed.size() == 2);
    EXPECT(meter.closed[0].totals.start + 45 == at(kMonday, 0, 0) && meter.closed[0].totals.home == kwh(0.185));
    EXPECT(meter.closed[1].totals.start + 45 == at(kTuesday, 0, 0) && meter.closed[1].totals.home == kwh(0.115));
}

void test_panel_day() {
    Meter meter;
    meter.read_panel(at(kMonday, 16, 0), 500);
    EXPECT(meter.day(kMonday).panels[0].reported && !meter.day(kMonday).panels[0].known);
    meter.read_panel(at(kMonday, 16, 5), 500.02);
    meter.read_panel(at(kTuesday, 8, 0), 500.05);
    meter.read_panel(at(kTuesday, 8, 5), 500.07);
    const PanelDayRecord monday = meter.day(kMonday).panels[0];
    const PanelDayRecord tuesday = meter.day(kTuesday).panels[0];
    EXPECT(monday.known && monday.energy == kwh(0.02) && !monday.estimated);
    EXPECT(tuesday.energy == kwh(0.05) && tuesday.steady == kwh(0.02) && tuesday.estimated);
    EXPECT(meter.day(kTuesday).totals.top_panel == kwh(0.02) &&
           meter.day(kTuesday).totals.top_power == 300'000);
}

void test_panel_bad_reads_and_reset() {
    Meter meter;
    meter.read_panel(at(kMonday, 10, 0), 500);
    meter.read_panel(at(kMonday, 10, 5), 500.02);
    meter.read_panel(at(kMonday, 10, 10), 0);
    meter.read_panel(at(kMonday, 10, 15), 0.01);
    EXPECT(meter.day(kMonday).panels[0].energy == kwh(0.03));
    meter.read_panel(at(kMonday, 10, 20), 500.08);
    EXPECT(meter.day(kMonday).panels[0].energy == kwh(0.08));
    meter.read_panel(at(kMonday, 10, 25), 0);
    for (int minute = 30; minute <= 180; minute += 5) meter.read_panel(at(kMonday, 10, minute), 0.02);
    meter.read_panel(at(kMonday, 13, 5), 500.1);
    EXPECT(meter.day(kMonday).panels[0].energy == kwh(0.1));
}

/// Only a jump back to the old value ends a run of bad reads: a counter that climbs back has started over.
void test_restarted_counters_pass_their_old_value() {
    Meter meter;
    meter.read(at(kMonday, 8, 0), 2, 2);
    for (int i = 1; i <= 40; ++i) meter.read(at(kMonday, 8, 5 * i), 0.1 * i, 0.1 * i);
    EXPECT(meter.day(kMonday).totals.solar == kwh(3.9) && meter.day(kMonday).totals.home == kwh(3.9));

    Meter panel;
    panel.read_panel(at(kMonday, 8, 0), 1.05);
    for (int i = 1; i <= 30; ++i) panel.read_panel(at(kMonday, 8, 5 * i), 0.033 * i);
    EXPECT(panel.day(kMonday).panels[0].energy == kwh(0.957));
}

void test_red_after_a_day_of_sun() {
    Meter meter;
    meter.read_panel(at(kMonday, 0, 0), 500);
    meter.read_panel(at(kMonday, 0, 5), 500.02);
    meter.read(at(kMonday, 0, 5), 23000, 31000);
    for (int minute = 10; minute <= 26 * 60; minute += 5) {
        meter.read(at(kMonday, 0, minute), 23000, 31000);
        meter.read_panel(at(kMonday, 0, minute) + 1, 500.02);
        EXPECT(meter.made_energy() == (minute < 24 * 60 + 5));
    }
    EXPECT(meter.producing_since(at(kTuesday, 2, 0)) == at(kTuesday, 0, 0));
    EXPECT(!meter.producing_since(at(kTuesday, 24, 0)));
}

/// A backwards grid sensor makes the home counter fall at night, which leaves `grid` without most of the hour.
void test_the_grid_counter_alone() {
    Meter meter;
    double home = 9000;
    for (int minute = 55; minute <= 190; minute += 5) {
        if (minute == 145) continue;
        const bool is_backwards = minute > 90;
        home += is_backwards ? -0.25 : 0.25;
        meter.read(at(kMonday, minute / 60, minute % 60), 5000, home);
    }
    EXPECT(metered_grid(meter.hour(kMonday, 1)) == kwh((30.75 - 29.25) / 5 * 0.25));
    EXPECT(meter.hour(kMonday, 1).grid != 0);
    EXPECT(metered_grid(meter.hour(kMonday, 2)) == -kwh(11 * 0.25));
    EXPECT(!metered_grid(meter.hour(kMonday, 0)) && !metered_grid(meter.hour(kMonday, 3)));

    meter.read(at(kMonday, 3, 15), 5000, home, -50'000);
    for (int minute = 200; minute <= 310; minute += 5) meter.read(at(kMonday, minute / 60, minute % 60), 5000, home);
    EXPECT(!(meter.hour(kMonday, 3).flags & kHourMetered) && meter.hour(kMonday, 4).flags & kHourMetered);
}

}

int main() {
    test_restart_over_midnight();
    test_the_grid_counter_alone();
    test_outage_over_midnight();
    test_clocks_forward();
    test_clocks_back();
    test_reset();
    test_one_bad_read();
    test_bad_reads_for_longer_than_the_window();
    test_bad_first_reading();
    test_change_of_source();
    test_impossible_jump();
    test_days_are_handed_over_after_three_hours();
    test_outage_while_two_days_are_open();
    test_panel_day();
    test_panel_bad_reads_and_reset();
    test_restarted_counters_pass_their_old_value();
    test_red_after_a_day_of_sun();
}
