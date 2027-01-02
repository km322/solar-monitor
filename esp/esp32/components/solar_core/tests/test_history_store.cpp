#include <map>
#include <memory>
#include <string>

#include "expect.hpp"
#include "made_history.hpp"
#include "sim_flash.hpp"
#include "solar/history_store.hpp"
#include "solar/timelapse.hpp"

using namespace solar;

namespace {

constexpr size_t kBoardSectors = 248;
/// What the rounding of a stored day may add to or take from an hour's solar or home.
constexpr Micro kHourError = 1'500;
constexpr Date kMonday{2026, 11, 9};

std::unique_ptr<HistoryStore> open(SimFlash& flash, const TimeZone& zone = los_angeles()) {
    auto store = std::make_unique<HistoryStore>(flash, zone);
    store->open();
    return store;
}

void add(HistoryStore& store, const std::vector<Poll>& polls) {
    for (const Poll& poll : polls) EXPECT(store.add(poll.time, poll.readings) == ReadingStore::Added::kStored);
}

Time day_time(int day, int hour = 0) { return minutes_into(add_days(kMonday, day), hour * 60); }

bool near(std::optional<Micro> a, std::optional<Micro> b, Micro most) {
    return a.has_value() == b.has_value() && std::abs(a.value_or(0) - b.value_or(0)) <= most;
}

int index_of(const HistoryStore& store, const char* serial) {
    for (int i = 0; i < store.panel_count(); ++i) {
        if (store.panel(i).serial == serial) return i;
    }
    return -1;
}

void expect_same(const HistoryStore& a, const HistoryStore& b) {
    EXPECT(a.newest() == b.newest() && a.first_day() == b.first_day() && a.has_grid() == b.has_grid());
    EXPECT(a.panel_count() == b.panel_count());
    for (int i = 0; i < a.panel_count(); ++i) {
        const PanelInfo x = a.panel(i);
        const PanelInfo y = b.panel(i);
        EXPECT(x.id == y.id && x.serial == y.serial && x.model == y.model && x.first_seen == y.first_seen);
        EXPECT(x.last.measured == y.last.measured && x.last.lifetime_kwh == y.last.lifetime_kwh);
        EXPECT(x.last.power_kw == y.last.power_kw && x.last.temp_c10 == y.last.temp_c10);
        EXPECT(x.last.dc_volts10 == y.last.dc_volts10 && x.made_energy == y.made_energy);
    }
    Time after_a = 0;
    Time after_b = 0;
    while (const DayRecord* day = a.next_day(after_a)) {
        const DayRecord x = *day;
        const DayRecord* y = b.next_day(after_b);
        EXPECT(y && after_a == after_b);
        uint8_t bytes_a[1024], bytes_b[1024];
        const size_t size = encode_day(x, bytes_a, sizeof bytes_a);
        EXPECT(size == encode_day(*y, bytes_b, sizeof bytes_b) && std::memcmp(bytes_a, bytes_b, size) == 0);
    }
    EXPECT(!b.next_day(after_b));
}

void test_layout() {
    const Layout board = Layout::for_size(kBoardSectors * kSectorBytes);
    EXPECT(board.state == 4 && board.days == 116 && board.readings == 128);
    SimFlash none(0);
    const auto store = open(none);
    EXPECT(store->add(day_time(0), Readings{}) == ReadingStore::Added::kFlashError);
}

/// Later firmware with a larger partition keeps the split that is in use.
void test_a_larger_partition() {
    SimFlash flash(24), larger(48);
    const auto store = open(flash);
    add(*store, MadeHouse(3).polls(day_time(0), day_time(4)));
    std::copy(flash.bytes().begin(), flash.bytes().end(), larger.bytes().begin());
    expect_same(*store, *open(larger));
}

/// Boards of version 0.11 had 616 sectors. The first start after that moves the newest readings; all days stay.
void test_a_smaller_partition() {
    SimFlash flash = former_flash({4, 381, 231});
    const auto before = open(flash);
    MadeHouse house(48);
    for (Poll& poll : house.polls(day_time(0), day_time(16))) {
        if (poll.time > day_time(9, 1) && poll.time < day_time(9, 2)) poll.readings.live.home_kw = -200'000;
        EXPECT(before->add(poll.time, poll.readings) == ReadingStore::Added::kStored);
    }
    flash.shrink(kBoardSectors);
    const auto after = open(flash);
    expect_same(*before, *after);
    EXPECT(before->home_below_zero(day_time(9))->count == 12 && after->home_below_zero(day_time(9))->count == 12);
    EXPECT(!before->readings_gone_before() && after->readings_gone_before() < day_time(9));
    add(*after, house.polls(day_time(16), day_time(18)));
    const int operations = flash.operations();
    expect_same(*after, *open(flash));
    EXPECT(flash.operations() == operations);
}

void test_empty() {
    SimFlash flash(24);
    const auto store = open(flash);
    EXPECT(!store->latest() && !store->first_day() && !store->has_grid() && store->newest() == 0);
    EXPECT(!store->energy(day_time(0), day_time(1)).has_data() && !store->peaks(0, day_time(1)).hour);
    EXPECT(store->panel_count() == 0 && !store->home_below_zero(0) && !store->producing_since(day_time(0)));
    Time after = 0;
    EXPECT(!store->next_day(after) && flash.operations() == 0);
}

void test_answers() {
    SimFlash flash(48);
    const auto store = open(flash);
    MadeHouse house(3);
    const std::vector<Poll> polls = house.polls(day_time(0, 8), day_time(3, 15));
    add(*store, polls);
    EXPECT(store->add(polls.back().time, polls.back().readings) == ReadingStore::Added::kTooOld);

    EXPECT(store->latest()->polled == polls.back().time);
    EXPECT(store->latest()->site.home_kw == polls.back().readings.live.home_kw);
    EXPECT(store->first_day() == day_time(0) && store->has_grid());
    EXPECT(store->site_read_on(day_time(0)) && store->site_read_on(day_time(3)));
    EXPECT(!store->site_read_on(day_time(-1)) && !store->site_read_on(day_time(4)));
    EXPECT(store->producing_since(day_time(3, 15)) > day_time(3, 6) && !store->producing_since(day_time(4)));

    for (int day = 0; day < 4; ++day) {
        const Energy whole = store->energy(day_time(day), day_time(day + 1));
        Energy sum;
        Micro best = 0;
        for (int hour = 0; hour < 24; ++hour) {
            const Energy part = store->energy(day_time(day, hour), day_time(day, hour + 1));
            EXPECT(part.complete ==
                   (day_time(day, hour) > day_time(0, 8) && day_time(day, hour) < day_time(3, 14)));
            if (!part.has_data()) continue;
            sum.solar = sum.solar.value_or(0) + *part.solar;
            sum.home = sum.home.value_or(0) + *part.home;
            sum.grid = sum.grid.value_or(0) + *part.grid;
            best = std::max({best, *part.solar, *part.home});
        }
        EXPECT(whole.solar == sum.solar && whole.home == sum.home && whole.grid == sum.grid &&
               !whole.estimated);
        EXPECT(whole.complete == (day == 1 || day == 2));
        const Peaks peaks = store->peaks(day_time(day), day_time(day + 1));
        EXPECT(near(peaks.hour, best, kHourError) && peaks.day == std::max(*sum.solar, *sum.home));
    }
    const Energy all = store->energy(day_time(-400), day_time(400));
    EXPECT(all.solar == *polls.back().readings.live.solar_kwh - *polls[0].readings.live.solar_kwh);

    const int panel = index_of(*store, "E00000000000002");
    EXPECT(panel == 1 && store->panel(panel).model == "AC_Module_Type_H" && store->panel(panel).made_energy);
    const uint8_t id = store->panel(panel).id;
    Micro made = 0;
    for (int day = 0; day < 4; ++day) made += *store->panel_day(id, day_time(day)).kwh;
    EXPECT(near(made, *polls.back().readings.panels[1].lifetime_kwh - *polls[0].readings.panels[1].lifetime_kwh,
                4 * kHourError));
    EXPECT(!store->panel_day(id, day_time(-1)).reported && !store->panel_day(id, day_time(4)).reported);
    const PanelPeaks peaks = store->panel_peaks(day_time(0));
    EXPECT(peaks.power_kw > 320'000 && peaks.power_kw <= 330'000);
    const Micro second_day = *store->panel_day(id, day_time(1)).kwh;
    EXPECT(peaks.day_kwh > second_day - 5'000 && peaks.day_kwh < second_day * 21 / 20);
    EXPECT(store->panel_peaks(day_time(4)).day_kwh == 0);

    expect_same(*store, *open(flash));
}

void test_reopening_writes_nothing() {
    SimFlash flash(24);
    add(*open(flash), MadeHouse(2).polls(day_time(0), day_time(4)));
    const int operations = flash.operations();
    open(flash);
    EXPECT(flash.operations() == operations);
}

void test_visit_readings() {
    SimFlash flash(48);
    const auto store = open(flash);
    const std::vector<Poll> polls = MadeHouse(3).polls(day_time(0, 8), day_time(2, 15));
    add(*store, polls);
    std::map<Time, int32_t> expected, found;
    for (const Poll& poll : polls) {
        if (poll.readings.panel_count < 3 || poll.time - 45 < day_time(2)) continue;
        expected[poll.time - 45] = *poll.readings.panels[2].power_kw;
    }
    store->visit_readings(day_time(2), ReadingVisit([&](const ReadingRecord& reading) {
        if (reading.panel_count == 3 && reading.panels[2].measured >= day_time(2)) {
            found[reading.panels[2].measured] = *reading.panels[2].power_kw;
        }
        return found.size() < 50;
    }));
    EXPECT(expected.size() > 80 && found.size() == 50);
    EXPECT(std::equal(found.begin(), found.end(), expected.begin(), [](const auto& a, const auto& b) {
        return a.first == b.first && std::abs(a.second - b.second) <= kPanelPowerStep / 2;
    }));
    EXPECT(!store->readings_gone_before());
}

void test_below_zero() {
    SimFlash flash(48);
    std::unique_ptr<HistoryStore> store = open(flash);
    MadeHouse house(1);
    for (Poll& poll : house.polls(day_time(0), day_time(9), 1200)) {
        const Time since = poll.time - day_time(0);
        if (since == 45 + 3600) poll.readings.live.home_kw = -200'000;
        if (since == 45 + 5 * 86400) poll.readings.live.home_kw = -100'001;
        if (since == 45 + 5 * 86400 + 1200) poll.readings.live.home_kw = -150'000;
        if (since == 45 + 6 * 86400) poll.readings.live.home_kw = -100'000;
        store->add(poll.time, poll.readings);
        if (since == 45 + 5 * 86400) {
            EXPECT(store->home_below_zero(poll.time - 7 * 86400)->count == 2);
            EXPECT(store->home_below_zero(poll.time - 7 * 86400)->lowest_kw == -200'000);
        }
    }
    for (int round = 0; round < 2; ++round) {
        const auto below = store->home_below_zero(day_time(9) - 7 * 86400);
        EXPECT(below && below->count == 2 && below->lowest_kw == -150'000);
        EXPECT(below->last == day_time(5) + 45 + 1200);
        EXPECT(!store->home_below_zero(day_time(5, 1)));
        store = open(flash);
    }
}

void test_hosts() {
    SimFlash flash(24);
    {
        const auto store = open(flash);
        store->set_configured_host(Host("pvs.local"));
        store->remember_pvs_host(Host("192.0.2.7"));
        const int operations = flash.operations();
        store->remember_pvs_host(Host("192.0.2.7"));
        store->set_configured_host(Host("pvs.local"));
        EXPECT(flash.operations() == operations);
    }
    const auto store = open(flash);
    store->set_configured_host(Host("pvs.local"));
    EXPECT(store->pvs_host() == Host("192.0.2.7"));
    store->set_configured_host(Host("192.0.2.8"));
    EXPECT(store->pvs_host().empty() && open(flash)->pvs_host().empty());
}

/// The PVS names the model of a new panel only later, when other panels already have the same one.
void test_a_model_that_comes_later() {
    SimFlash flash(24);
    std::vector<Poll> polls = MadeHouse(2).polls(day_time(0, 12), day_time(0, 13));
    polls[0].readings.panel_count = 1;
    polls[1].readings.panels[1].model = {};
    add(*open(flash), polls);
    EXPECT(open(flash)->panel(1).model == "AC_Module_Type_H");
}

/// A panel that was only seen while the clock was wrong counts from its next reading.
void test_a_panel_first_seen_in_the_future() {
    SimFlash flash(24);
    const auto store = open(flash);
    MadeHouse house(2);
    Poll before = house.poll(day_time(0, 12), 300);
    before.readings.panel_count = 1;
    add(*store, {before, house.poll(day_time(40, 12), 300)});
    EXPECT(store->panel(1).first_seen > day_time(40));
    const Poll after = house.poll(day_time(0, 13), 300);
    store->drop_after(after.time);
    EXPECT(store->panel_count() == 1);
    add(*store, {after});
    EXPECT(store->panel(1).first_seen == after.time - 45);
    expect_same(*store, *open(flash));
}

/// The power went after a new panel was saved and before its reading, while the clock was wrong.
void test_a_cut_while_a_panel_is_first_seen_in_the_future() {
    SimFlash flash(24);
    MadeHouse house(2);
    Poll before = house.poll(day_time(0, 12), 300);
    before.readings.panel_count = 1;
    const Poll ahead = house.poll(day_time(40, 12), 300);
    add(*open(flash), {before});
    flash.cut_at(5, 0);
    EXPECT(open(flash)->add(ahead.time, ahead.readings) == ReadingStore::Added::kFlashError);
    flash.power_on();
    const auto store = open(flash);
    EXPECT(store->newest() == before.time && store->panel_count() == 1);
    const Poll after = house.poll(day_time(0, 13), 300);
    add(*store, {after});
    EXPECT(store->panel_count() == 2 && store->panel(1).first_seen == after.time - 45);
    expect_same(*store, *open(flash));
}

/// Version 0.11 stored a panel's power and energy exactly. Its readings stay as they were.
void test_readings_of_the_first_version() {
    SimFlash flash(24);
    const std::vector<Poll> polls = MadeHouse(3).polls(day_time(0, 10), day_time(0, 14));
    add(*open(flash), {polls[0]});
    const Layout layout = Layout::for_size(flash.size());
    SectorLog log(flash, LogKind::kReadings, 1);
    log.open(layout.state + layout.days, layout.readings);
    SectorValues values;
    std::map<Time, int32_t> expected, found;
    for (size_t i = 1; i < polls.size(); ++i) {
        const Readings& readings = polls[i].readings;
        ReadingRecord record;
        record.polled = static_cast<uint32_t>(polls[i].time);
        record.site = site_reading(readings, polls[i].time);
        for (int id = 0; id < readings.panel_count; ++id) {
            const PanelReading& panel = readings.panels[id];
            record.panels[record.panel_count++] = {static_cast<uint8_t>(id),
                                                   static_cast<uint32_t>(*panel.measured),
                                                   *panel.power_kw * kPanelPowerStep,
                                                   *panel.lifetime_kwh * kPanelEnergyStep,
                                                   panel.temp_c10,
                                                   panel.dc_volts10};
        }
        uint8_t bytes[1024];
        SectorValues next = values;
        size_t size = encode_reading(record, next, bytes, sizeof bytes);
        if (!log.fits(size)) size = encode_reading(record, next = SectorValues{}, bytes, sizeof bytes);
        EXPECT(log.append(record.polled, bytes, size));
        values = next;
        expected[*readings.panels[2].measured] = *readings.panels[2].power_kw;
    }
    const auto store = open(flash);
    store->visit_readings(polls[1].time, ReadingVisit([&](const ReadingRecord& reading) {
        if (reading.polled > polls[0].time) found[reading.panels[2].measured] = *reading.panels[2].power_kw;
        return true;
    }));
    EXPECT(expected.size() > 40 && found == expected);
    EXPECT(store->newest() == polls.back().time);
    EXPECT(store->panel(2).last.lifetime_kwh == polls.back().readings.panels[2].lifetime_kwh);
}

void set_serial(Readings& readings, int panel, int number) {
    char serial[kSerialBytes];
    std::snprintf(serial, sizeof serial, "E%014d", number);
    readings.panels[panel].serial = Serial(serial);
}

/// All 64 ids are taken; then panel 3 is replaced, and a day later its id goes to the new serial.
void test_an_id_is_used_again() {
    SimFlash flash(48);
    const auto store = open(flash);
    MadeHouse house(64);
    for (Poll& poll : house.polls(day_time(0), day_time(4), 1200)) {
        if (poll.time > day_time(1, 12) && poll.readings.panel_count == 64) {
            set_serial(poll.readings, 2, 100);
            poll.readings.panels[2].model = Model("New");
        }
        EXPECT(store->add(poll.time, poll.readings) == ReadingStore::Added::kStored);
        EXPECT(store->panel_count() <= 64);
        if (poll.time > day_time(1, 12) && poll.time < day_time(2, 8))
            EXPECT(index_of(*store, "E00000000000100") < 0);
    }
    EXPECT(index_of(*store, "E00000000000003") < 0);
    const int index = index_of(*store, "E00000000000100");
    EXPECT(index == 63 && store->panel(index).model == "New");
    const uint8_t id = store->panel(index).id;
    EXPECT(store->panel(index).first_seen > day_time(2, 11));
    EXPECT(!store->panel_day(id, day_time(1)).reported && store->panel_day(id, day_time(3)).kwh > kOne);
    int readings = 0;
    store->visit_readings(day_time(0), ReadingVisit([&](const ReadingRecord& reading) {
        for (int i = 0; i < reading.panel_count; ++i) {
            if (reading.panels[i].id != id) continue;
            EXPECT(reading.panels[i].measured >= store->panel(index).first_seen);
            ++readings;
        }
        return true;
    }));
    EXPECT(readings > 30);
    expect_same(*store, *open(flash));
}

/// All 64 ids are taken and two panels are silent, but the PVS still lists one of them. A new serial, the first in
/// the list, gets one of the two ids and keeps it.
void test_a_silent_panel_that_is_still_listed() {
    SimFlash flash(48);
    const auto store = open(flash);
    PanelReading listed;
    int operations = 0;
    for (Poll& poll : MadeHouse(64).polls(day_time(0), day_time(4), 1200)) {
        Readings& readings = poll.readings;
        const bool all = readings.panel_count == 64;
        if (all && poll.time < day_time(1)) listed = readings.panels[40];
        if (all && poll.time > day_time(1)) {
            readings.panels[40] = listed;
            if (poll.time < day_time(3)) {
                readings.panel_count = 63;
            } else {
                set_serial(readings, 63, 0);
            }
        }
        readings.sort_panels();
        const int before = flash.operations();
        EXPECT(store->add(poll.time, readings) == ReadingStore::Added::kStored);
        if (poll.time < day_time(3, 15)) continue;
        operations = std::max(operations, flash.operations() - before);
        EXPECT(store->panel(0).serial == "E00000000000000" && store->panel(0).first_seen < day_time(3, 12));
    }
    EXPECT(operations > 0 && operations <= 4);
}

/// After an outage of days every panel has been silent. A panel that was replaced meanwhile gives its id away, not
/// one of those that are back.
void test_a_panel_replaced_during_an_outage() {
    SimFlash flash(48);
    const auto store = open(flash);
    MadeHouse house(64);
    add(*store, house.polls(day_time(0), day_time(1), 1200));
    Poll poll = house.poll(day_time(4, 12), 3 * kDaySeconds);
    EXPECT(poll.readings.panel_count == 64);
    set_serial(poll.readings, 50, 0);
    poll.readings.sort_panels();
    EXPECT(store->add(poll.time, poll.readings) == ReadingStore::Added::kStored);
    EXPECT(store->panel_count() == 64 && index_of(*store, "E00000000000051") < 0);
    for (int i = 0; i < 64; ++i) EXPECT((store->panel(i).first_seen < day_time(1)) == (i != 0));
}

/// The rings go round: a silent panel, the grid and every day stay known after their readings are gone.
void test_full_rings() {
    SimFlash flash(24);
    const Layout layout = Layout::for_size(flash.size());
    EXPECT(layout.readings == 9);
    std::unique_ptr<HistoryStore> store = open(flash);
    MadeHouse house(6);
    Micro first_days = 0;
    PanelSample silent;
    for (Poll& poll : house.polls(day_time(0), day_time(40), 1500)) {
        LiveValues& live = poll.readings.live;
        if (poll.time > day_time(2)) {
            live.grid_kwh.reset();
            if (poll.readings.panel_count == 6) poll.readings.panel_count = 5;
        }
        EXPECT(store->add(poll.time, poll.readings) == ReadingStore::Added::kStored);
        if (poll.time < day_time(2)) {
            first_days = *store->energy(day_time(0), day_time(2)).solar;
            if (store->panel_count() == 6) silent = store->panel(5).last;
        }
    }
    for (int round = 0; round < 2; ++round) {
        EXPECT(store->energy(day_time(0), day_time(2)).solar == first_days);
        EXPECT(store->first_day() == day_time(0) && store->has_grid() && store->panel_count() == 6);
        const PanelSample last = store->panel(5).last;
        EXPECT(last.measured == silent.measured && last.lifetime_kwh == silent.lifetime_kwh);
        EXPECT(last.temp_c10 == silent.temp_c10 && last.dc_volts10 == silent.dc_volts10);
        EXPECT(store->panel_day(store->panel(5).id, day_time(1)).kwh > kOne);
        store = open(flash);
    }
}

/// 800 days in 11 sectors: the first ones go, the others stay right.
void test_first_day_moves_on() {
    SimFlash flash(24);
    const auto store = open(flash);
    std::map<int, Micro> made;
    Micro counter = 23'000 * kOne;
    for (int day = 0; day < 800; ++day) {
        for (int hour : {11, 12}) {
            Readings readings;
            readings.live.time = day_time(day, hour);
            readings.live.solar_kwh = counter;
            EXPECT(store->add(day_time(day, hour), readings) == ReadingStore::Added::kStored);
            counter += hour == 11 ? 3 * kOne + day : 0;
        }
    }
    const Time first = *store->first_day();
    EXPECT(first > day_time(200) && first < day_time(300));
    for (int day = 0; day < 800; ++day) {
        const auto solar = store->energy(day_time(day), day_time(day + 1)).solar;
        EXPECT(solar.has_value() == (day_time(day) >= first) && (!solar || *solar == 3 * kOne + day));
    }
}

/// No hour is lost or counted twice when the time zone changes, to the east or to the west.
void test_time_zone_change() {
    for (const char* name : {"America/New_York", "Pacific/Honolulu"}) {
        const TimeZone& other = *TimeZone::find(name);
        SimFlash flash(48);
        const std::vector<Poll> polls = MadeHouse(3).polls(day_time(0, 8), day_time(6, 15));
        const size_t half = polls.size() / 2;
        add(*open(flash), {polls.begin(), polls.begin() + static_cast<long>(half)});
        const auto store = open(flash, other);
        add(*store, {polls.begin() + static_cast<long>(half), polls.end()});
        const auto same_zone = std::make_unique<SimFlash>(48);
        const auto expected = open(*same_zone);
        add(*expected, polls);
        for (Time hour = day_time(0); hour < day_time(7); hour += 3600) {
            const Energy a = store->energy(hour, hour + 3600);
            const Energy b = expected->energy(hour, hour + 3600);
            EXPECT(near(a.solar, b.solar, 2 * kHourError) && near(a.home, b.home, 2 * kHourError));
            EXPECT(near(a.grid, b.grid, 4 * kHourError) && a.complete == b.complete);
        }
        const Date tuesday = add_days(kMonday, 1);
        EXPECT(store->panel_day(store->panel(0).id, other.midnight(tuesday)).kwh ==
               expected->panel_day(expected->panel(0).id, day_time(1)).kwh);
        EXPECT(store->first_day() == other.midnight(kMonday));
    }
}

/// The PVS's counters may start over at any place in a sector.
void test_counters_start_over() {
    SimFlash flash(48);
    const auto store = open(flash);
    for (Poll poll : MadeHouse(48).polls(day_time(0, 8), day_time(0, 16))) {
        add(*store, {poll});
        poll.time += 300;
        LiveValues& live = poll.readings.live;
        live.solar_kwh = live.home_kwh = live.grid_kwh = 0;
        for (PanelReading& panel : poll.readings.panels) {
            if (panel.measured) *panel.measured += 300;
            panel.lifetime_kwh = 0;
        }
        SimFlash copy(48);
        copy.bytes() = flash.bytes();
        add(*open(copy), {poll});
        EXPECT(open(copy)->latest()->site.home_kwh == 0);
    }
}

/// Values no PVS sends must not make the sums overflow or a stored reading unreadable.
void test_absurd_values() {
    SimFlash flash(24);
    const auto store = open(flash);
    std::vector<Poll> polls = MadeHouse(2).polls(day_time(0, 9), day_time(0, 12));
    for (size_t i = 3; i < 12; ++i) {
        Readings& readings = polls[i].readings;
        Identity identity;
        ReadingsCollector collector(readings, identity);
        const char* const huge = i % 2 ? "9.2e12" : "-9.2e12";
        for (const char* name : {"pv_en", "site_load_en", "net_en", "pv_p", "site_load_p", "net_p"}) {
            collector.on_var(std::string("/sys/livedata/") + name, huge);
        }
        collector.on_var("/sys/devices/inverter/0/ltea3phsumKwh", huge);
        EXPECT(!readings.live.solar_kwh && !readings.panels[0].lifetime_kwh);
        readings.panels[1].measured = i % 2 ? INT64_MAX : INT64_MIN;
    }
    add(*store, polls);
    expect_same(*store, *open(flash));
    EXPECT(store->panel(1).last.measured == polls.back().time - 45);
}

/// Opening any flash at all must end well, and the board must be able to go on.
void test_garbage() {
    SimFlash good(24);
    add(*open(good), MadeHouse(4).polls(day_time(0), day_time(5), 900));
    std::minstd_rand random(3);
    const Poll poll = MadeHouse(4).poll(day_time(5000, 12), 300);
    for (int round = 0; round < 600; ++round) {
        SimFlash flash(24);
        std::vector<uint8_t>& bytes = flash.bytes();
        if (round % 6) bytes = good.bytes();
        const int changes = round % 6 ? round / 6 : static_cast<int>(bytes.size());
        for (int i = 0; i < changes; ++i) bytes[random() % bytes.size()] = static_cast<uint8_t>(random());
        if (round % 2) {
            for (size_t sector = 0; sector < 24; ++sector) {
                uint8_t* start = &bytes[sector * kSectorBytes];
                for (size_t at = SectorLog::kSectorHeaderBytes; at + 8 < kSectorBytes;) {
                    const size_t size = start[at] | start[at + 1] << 8;
                    if (size == 0 || at + 8 + size > kSectorBytes) break;
                    if (random() % 50 == 0) start[at + 8 + random() % size] = static_cast<uint8_t>(random());
                    const uint32_t crc = crc32(start + at + 8, size, crc32(start + at, 3));
                    for (int i = 0; i < 4; ++i) start[at + 4 + i] = static_cast<uint8_t>(crc >> (8 * i));
                    at += (8 + size + 3) & ~size_t{3};
                }
            }
        }
        const auto store = open(flash);
        store->energy(0, day_time(6000));
        store->energy(day_time(1, 3), day_time(3, 4));
        store->peaks(0, day_time(6000));
        store->panel_peaks(0);
        Time after = 0;
        while (store->next_day(after)) {
        }
        for (int i = 0; i < store->panel_count(); ++i) store->panel(i);
        if (store->newest() < poll.time)
            EXPECT(store->add(poll.time, poll.readings) == ReadingStore::Added::kStored);
    }
}

/// What the board keeps in June, as DESIGN.md section 2 says: years of days, days of readings, and how many days back a
/// replay goes at 8 PM.
void test_sizes() {
    struct {
        int panels;
        double panel_kw;
        double years, days;
        int replays;
        bool wrong_grid = false;
    } constexpr kHouses[] = {{20, 0.33, 7, 15, 11},       {48, 0.33, 5, 7, 3},       {48, 0.42, 5, 7, 3},
                             {64, 0.42, 5, 5, 1},         {20, 0.33, 5, 15, 11, true}, {48, 0.42, 4, 7, 3, true},
                             {64, 0.42, 4, 5, 1, true}};
    for (const auto& house : kHouses) {
        SimFlash flash(kBoardSectors);
        const auto store = open(flash);
        std::vector<Poll> polls = MadeHouse(house.panels, 14.5, house.panel_kw).polls(day_time(0), day_time(20, 20));
        for (Poll& poll : polls) poll.readings.live.grid_kwh = *poll.readings.live.grid_kwh * (house.wrong_grid ? 2 : 1);
        add(*store, polls);
        size_t largest = 0;
        Time after = day_time(0);
        while (const DayRecord* day = after < day_time(19) ? store->next_day(after) : nullptr) {
            uint8_t bytes[1024];
            largest = std::max(largest, encode_day(*day, bytes, sizeof bytes));
        }
        const size_t stored = SectorLog::kRecordHeaderBytes + (largest + 3) / 4 * 4;
        const size_t in_a_sector = (kSectorBytes - SectorLog::kSectorHeaderBytes) / stored;
        const double years =
            static_cast<double>((Layout::for_size(flash.size()).days - 1) * in_a_sector) / 365.25;
        const double days = static_cast<double>(store->newest() - *store->readings_gone_before()) / kDaySeconds;
        int replays = 0;
        while (day_time(20 - replays - 1) >= first_whole_day(*store)) ++replays;
        std::printf("%d panels of %.0f W%s: day records of %zu bytes, %.1f years; readings of %.1f days, replay %d days back\n",
                    house.panels, house.panel_kw * 1000, house.wrong_grid ? ", wrong grid counter" : "", stored, years, days, replays);
        EXPECT(years >= house.years && days >= house.days && replays >= house.replays);
    }
}

}

int main() {
    test_layout();
    test_a_larger_partition();
    test_a_smaller_partition();
    test_empty();
    test_answers();
    test_reopening_writes_nothing();
    test_visit_readings();
    test_below_zero();
    test_hosts();
    test_a_model_that_comes_later();
    test_a_panel_first_seen_in_the_future();
    test_a_cut_while_a_panel_is_first_seen_in_the_future();
    test_readings_of_the_first_version();
    test_an_id_is_used_again();
    test_a_silent_panel_that_is_still_listed();
    test_a_panel_replaced_during_an_outage();
    test_full_rings();
    test_first_day_moves_on();
    test_time_zone_change();
    test_counters_start_over();
    test_absurd_values();
    test_garbage();
    test_sizes();
}
