#include "solar/timelapse.hpp"

#include <utility>

#include "expect.hpp"
#include "fake_history.hpp"
#include "made_history.hpp"
#include "sim_flash.hpp"
#include "solar/history_store.hpp"
#include "text_sink.hpp"

using namespace solar;

namespace {

constexpr Date kMonday{2026, 11, 9};
constexpr char kNoFrames[] = R"("frames": [], )";

/// The whole answer; `meanwhile` is called before each of its frames.
template <class Meanwhile>
std::string timelapse(const HistoryReader& history, Date date, Time now, Meanwhile meanwhile,
                      const CardStatus* card = nullptr) {
    const PollStatus polls;
    const ApiContext context{history, los_angeles(), polls, "Test Home", now, card};
    static Timelapse::Panel panels[kMaxPanels];
    return json_text([&](Json& json) {
        Timelapse answer(context, date, panels);
        json.begin_object();
        answer.write_dates(json);
        answer.write_day(json);
        do {
            meanwhile();
        } while (answer.write_next(json));
        answer.write_scale(json);
        json.end_object();
    });
}

std::string timelapse(const HistoryReader& history, Date date, Time now) {
    return timelapse(history, date, now, [] {});
}

bool has(const std::string& text, std::string_view part) { return text.find(part) != std::string::npos; }

DayRecord day_with_a_panel(Date date) {
    DayRecord day;
    day.totals.start = static_cast<uint32_t>(los_angeles().midnight(date));
    day.panels[1].reported = true;
    return day;
}

void add_reading(FakeHistory& history, uint32_t measured, std::initializer_list<PanelSample> samples) {
    ReadingRecord reading;
    reading.polled = measured + 45;
    for (PanelSample sample : samples) {
        sample.measured = measured;
        reading.panels[reading.panel_count++] = sample;
    }
    history.readings.push_back(reading);
}

/// Two panels on a Friday evening and, after an outage, at noon on Monday, when the second one is heard later.
FakeHistory two_panels() {
    const auto noon = static_cast<uint32_t>(minutes_into(kMonday, 12 * 60));
    FakeHistory history;
    for (const char* serial : {"E2", "E1"}) {
        PanelInfo panel;
        panel.id = static_cast<uint8_t>(history.panels.size());
        panel.serial = serial;
        panel.first_seen = 9 - panel.id;
        panel.last.measured = noon;
        history.panels.push_back(panel);
    }
    history.days = {day_with_a_panel(add_days(kMonday, -3)), day_with_a_panel(kMonday)};
    add_reading(history, noon - 67 * 3600, {{0, 0, 0, 200 * kOne, {}, {}}, {1, 0, 0, 100 * kOne, {}, {}}});
    add_reading(history, noon - 600, {{1, 0, 212'400, 100'110'000, {}, {}}});
    add_reading(history, noon - 300, {{0, 0, 250'000, 200'200'000, {}, {}}, {1, 0, {}, 100'135'000, {}, {}}});
    add_reading(history, noon, {{0, 0, 310'000, 200'225'000, {}, {}}});
    return history;
}

void test_a_day() {
    const Time noon = minutes_into(kMonday, 12 * 60);
    EXPECT(timelapse(two_panels(), kMonday, noon) ==
           R"({"date": "2026-11-09", "title": "Monday, November 9, 2026", "first": "2026-11-06", )"
           R"("prev": "2026-11-06", "next": null, )"
           R"("panels": [{"sn": "E1", "number": 1}, {"sn": "E2", "number": 2}], "frames": [)"
           R"({"t": 1794253800, "power_w": [212.4, null], "energy_kwh": [0.11, null]}, )"
           R"({"t": 1794254100, "power_w": [0.0, 250.0], "energy_kwh": [0.135, 0.2]}, )"
           R"({"t": 1794254400, "power_w": [null, 310.0], "energy_kwh": [0.135, 0.225]}], )"
           R"("scale": {"power_w_max": 320.0, "today_kwh_max": 1.92}})");
}

void test_other_days() {
    FakeHistory history = two_panels();
    const Time now = minutes_into(kMonday, 12 * 60);
    EXPECT(timelapse(FakeHistory(), kMonday, now) ==
           R"({"date": "2026-11-09", "title": "Monday, November 9, 2026", "first": null, "prev": null, )"
           R"("next": null, "panels": [], "frames": [], "scale": {"power_w_max": null, "today_kwh_max": null}})");

    history.days.insert(history.days.begin(), day_with_a_panel({2026, 11, 1}));
    history.days.insert(history.days.begin() + 1, day_with_a_panel({2026, 11, 3}));
    history.days[1].panels[1].reported = false;
    history.days.push_back(day_with_a_panel(add_days(kMonday, 1)));
    EXPECT(has(timelapse(history, kMonday, now), R"("first": "2026-11-01", "prev": "2026-11-06", "next": null, )"));
    const std::string third = timelapse(history, {2026, 11, 3}, now);
    EXPECT(has(third, R"("first": "2026-11-01", "prev": "2026-11-01", "next": "2026-11-06", )"));
    EXPECT(has(third, kNoFrames));
}

/// Energy that a frame showed is never taken back: bad reads that climb don't count.
void test_bad_reads() {
    const auto noon = static_cast<uint32_t>(minutes_into(kMonday, 12 * 60));
    FakeHistory history = two_panels();
    add_reading(history, noon + 300, {{1, 0, 0, 0, {}, {}}});
    add_reading(history, noon + 600, {{1, 0, 0, 20'000, {}, {}}});
    add_reading(history, noon + 900, {{1, 0, 200'000, 100'160'000, {}, {}}});
    EXPECT(has(timelapse(history, kMonday, noon + 900),
               R"({"t": 1794254700, "power_w": [0.0, null], "energy_kwh": [0.135, 0.225]}, )"
               R"({"t": 1794255000, "power_w": [0.0, null], "energy_kwh": [0.135, 0.225]}, )"
               R"({"t": 1794255300, "power_w": [200.0, null], "energy_kwh": [0.16, 0.225]}], )"));
}

/// Days whose readings are gone are listed while the SD card has their replay.
void test_days_that_only_the_card_has() {
    const Time now = minutes_into(kMonday, 12 * 60);
    FakeHistory history = two_panels();
    history.gone_before = now - kPanelLookback;
    EXPECT(has(timelapse(history, kMonday, now), R"("first": null, "prev": null, )"));
    CardStatus card;
    card.first_replay = add_days(kMonday, -3);
    EXPECT(has(timelapse(history, kMonday, now, [] {}, &card), R"("first": "2026-11-06", "prev": "2026-11-06", )"));
}

/// The reading that ends a day at 3 AM may still bring one of the evening before, and a later one no more.
void test_a_reading_that_comes_after_its_day() {
    SimFlash flash(48);
    HistoryStore store(flash, los_angeles());
    store.open();
    const Time midnight = minutes_into(add_days(kMonday, 1), 0);
    double kwh = 100;
    for (const auto& [polled, measured] : {std::pair{-60, -61}, {180, -4}, {185, -3}}) {
        Readings readings;
        PanelReading& panel = readings.panels[readings.panel_count++];
        panel.serial = Serial("E1");
        panel.measured = midnight + measured * 60;
        panel.lifetime_kwh = micro(kwh += 0.01);
        store.add(midnight + polled * 60, readings);
    }
    EXPECT(store.panel_day(0, minutes_into(kMonday, 0)).kwh == kOne / 100);
    EXPECT(has(timelapse(store, kMonday, store.newest()), R"("energy_kwh": [0.01]}], )"));
}

/// The rings go round, also while an answer is written. Days that lack a reading are left out, and all others end
/// with what the panels made, which is in whole Wh once the day is stored.
void test_days_whose_readings_are_gone() {
    const std::string kEnergy = R"("energy_kwh": [)";
    SimFlash flash(48);
    HistoryStore store(flash, los_angeles());
    store.open();
    const Date last = add_days(kMonday, 39);
    const auto polls = MadeHouse(6).polls(minutes_into(kMonday, 0), minutes_into(add_days(last, 1), 0));
    size_t next = 0;
    const auto add = [&] { store.add(polls[next].time, polls[next].readings), ++next; };
    while (polls[next].time < minutes_into(last, 9 * 60)) add();
    const Time oldest = *store.readings_gone_before();
    int days = 0;
    std::string first;
    for (Date date = kMonday; !(last < date); date = add_days(date, 1)) {
        const Time midnight = los_angeles().midnight(date);
        const std::string answer = timelapse(store, date, store.newest());
        EXPECT(has(answer, kNoFrames) == (midnight < oldest + 3 * 86'400));
        if (has(answer, kNoFrames)) continue;
        if (!days++) first = std::string(R"("first": ")") + to_iso(date).c_str();
        EXPECT(has(answer, first) && has(answer, R"("prev": null, )") == (days == 1));
        size_t at = answer.rfind(kEnergy) + kEnergy.size();
        for (int i = 0; i < 6; ++i) {
            size_t length = 0;
            const Micro end = micro(std::stod(answer.substr(at), &length));
            EXPECT(std::abs(end - *store.panel_day(store.panel(i).id, midnight).kwh) <= 1'000);
            at += length + 2;
        }
    }
    EXPECT(days >= 2);

    const Date yesterday = add_days(last, -1);
    const std::string expected = timelapse(store, yesterday, store.newest());
    const Time now = store.newest();
    EXPECT(timelapse(store, yesterday, now, add) == expected);
    EXPECT(next < polls.size() && store.readings_gone_before() > oldest);
}

}

int main() {
    test_a_day();
    test_other_days();
    test_bad_reads();
    test_days_that_only_the_card_has();
    test_a_reading_that_comes_after_its_day();
    test_days_whose_readings_are_gone();
}
