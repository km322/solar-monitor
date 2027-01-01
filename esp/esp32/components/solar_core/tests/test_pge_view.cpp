#include <string>

#include "expect.hpp"
#include "fake_history.hpp"
#include "fake_pge.hpp"
#include "fake_pvs.hpp"
#include "made_history.hpp"
#include "solar/pge_view.hpp"
#include "text_sink.hpp"

using namespace solar;

namespace {

constexpr Date kDay{2026, 11, 10};
constexpr uint8_t kGood = kHourSolar | kHourHome | kHourGrid | kHourFull;

struct World {
    World() {
        clock.time = minutes_into(kDay, 36 * 60);
        history.reading = StoredReading{clock.time, {}};
        history.days.resize(2);
        for (int i = 0; i < 2; ++i) {
            DayTotals& totals = history.days[static_cast<size_t>(i)].totals;
            totals.start = static_cast<uint32_t>(minutes_into(kDay, i * 24 * 60));
            totals.hours = 24;
        }
        hours.begin(clock.time);
    }
    /// What both meters say about an hour of kDay.
    void hour(int index, double pvs, double utility, uint8_t flags = kGood) {
        HourRecord& record = history.days[static_cast<size_t>(index / 24)].hours[index % 24];
        record.grid = micro(pvs);
        record.flags = flags;
        hours.set(minutes_into(kDay, index * 60), micro(utility));
    }
    template <class Write>
    std::string text(Write write) const {
        const ApiContext context{history, los_angeles(), polls, "", clock.time, nullptr, {}, &sync, &hours};
        return json_text([&](Json& json) { write(json, context); });
    }
    std::string report() const { return text(write_pge_report); }
    bool reports(const std::string& part) const { return report().find(part) != std::string::npos; }

    FakePge internet;
    FakeClock clock;
    FakeLock lock;
    FakeHistory history;
    PollStatus polls;
    PgeLogin login;
    FakePgeStore store;
    FakePgeRoom room{internet, clock, login};
    PgeSync sync{room, store, history, los_angeles(), clock, lock};
    PgeHours hours;
};

void test_nothing_pulled_yet() {
    World world;
    EXPECT(world.report() ==
           R"({"status": {"state": "idle", "options": [], "problem": null, "last_sync": null, "last_attempt": null, )"
           R"("last_error": null, "last_full_sync": null, "needs_code": false, "auth_failed": false}, )"
           R"("has_grid_meter": true, "tolerance_kwh": 0.5, "tolerance_pct": 10, "summary": null, "days": [], )"
           R"("flagged": [], "flagged_total": 0, "older_since": null, "can_pull_all": false})");
}

void test_the_tolerance_and_the_kinds() {
    struct Case {
        double pvs, pge;
        const char* kind;
    };
    for (const Case& hour : {Case{2, 2.5, nullptr}, Case{2, 2.500001, nullptr}, Case{2, 2.5002, "pvs_low"}, Case{0, 0.5, nullptr},
                             Case{10, 11.1, nullptr}, Case{10, 11.2, "pvs_low"}, Case{12, 10.8, nullptr}, Case{12, 10.7, "pvs_high"},
                             Case{-3, 4, "reversed"}, Case{1, -1, "reversed"}, Case{-0.9, 4, "pvs_low"}, Case{3, -0.5, "pvs_high"},
                             Case{-1, -2, "pvs_high"}, Case{-0.2, 0.3, nullptr}}) {
        World world;
        world.hour(0, 0, 0);
        world.hour(5, hour.pvs, hour.pge);
        EXPECT(world.reports(hour.kind ? std::string("\"kind\": \"") + hour.kind + "\"" : "\"flagged\": []"));
        EXPECT(world.reports(hour.kind ? "\"matched\": 1, \"flagged\": 1" : "\"matched\": 2, \"flagged\": 0"));
    }
}

void test_what_cannot_be_compared() {
    World world;
    world.hour(2, 1, 9, kGood & ~kHourFull);
    world.hour(3, 1, 1);
    world.hour(4, 1, 9, kGood | kHourEstimated);
    world.hour(5, 1, 9, kHourSolar | kHourFull);
    world.hour(6, 1, 9, kHourSolar | kHourFull | kHourMetered);
    world.history.days[0].hours[6].metered = micro(-9);
    world.hour(35, 1, 9);
    world.hours.set(minutes_into(kDay, 36 * 60), kOne);
    world.hours.set(minutes_into(kDay, -60), kOne);
    EXPECT(world.reports(R"("hours": 7, "matched": 1, "flagged": 2, "no_pvs": 2, "estimated": 2, "pge_net": 19.0, "pvs_net": -7.0)"));
    world.clock.time += kDaySeconds;
    world.hours.set(minutes_into(kDay, 36 * 60), std::nullopt);
    EXPECT(world.reports(R"("hours": 6, "matched": 1, "flagged": 2, "no_pvs": 1, "estimated": 2)"));
}

void test_days_and_hours_are_newest_first() {
    World world;
    for (int i = 0; i < 30; ++i) world.hour(i, 1, i % 10 ? 1 : 4);
    const std::string report = world.report();
    const size_t days = report.find(R"("days": [{"date": "2026-11-11", "hours": 6, "matched": 6, "flagged": 0)");
    EXPECT(days != report.npos && report.find(R"({"date": "2026-11-10", "hours": 24, "matched": 21, "flagged": 3)") > days);
    EXPECT(world.reports(R"("flagged_total": 3)"));
    size_t last = report.npos;
    for (int i = 0; i < 30; i += 10) {
        const size_t at = report.find(R"({"start": )" + std::to_string(minutes_into(kDay, i * 60)));
        EXPECT(at != report.npos && (last == report.npos || at < last));
        last = at;
    }
}

void test_no_more_than_200_hours_are_listed() {
    World world;
    world.history.days.clear();
    for (int day = 0; day < 10; ++day) {
        DayRecord record;
        record.totals.start = static_cast<uint32_t>(minutes_into({2026, 11, static_cast<uint8_t>(1 + day)}, 0));
        record.totals.hours = record.totals.start == minutes_into({2026, 11, 1}, 0) ? 25 : 24;
        for (int i = 0; i < record.totals.hours; ++i) {
            record.hours[i].flags = kGood;
            world.hours.set(Time{record.totals.start} + i * kHourSeconds, 5 * kOne);
        }
        world.history.days.push_back(record);
    }
    const std::string report = world.report();
    size_t count = 0;
    for (size_t at = 0; (at = report.find("\"kind\"", at)) != report.npos; ++at) ++count;
    EXPECT(count == 200 && world.reports("\"flagged_total\": 241"));
}

void test_home() {
    World world;
    world.clock.time = minutes_into(kDay, 8 * 24 * 60);
    world.history.reading->polled = world.clock.time;
    world.hours.begin(world.clock.time);
    for (int i = 0; i < 48; ++i) world.hour(i, 1, 4);
    EXPECT(world.text(write_pge_check) ==
           R"({"days": 7, "flagged": 24, "status": {"last_attempt": null, "last_error": null, "needs_code": false, )"
           R"("auth_failed": false}})");
    EXPECT(json_text([&](Json& json) { write_pge_check(json, {world.history, los_angeles(), world.polls, "", 0}); }) == "null");
}

void test_the_first_day() {
    World world;
    const Time midnight = minutes_into(kDay, 0);
    EXPECT(first_day_checked(world.history, los_angeles(), midnight - 100) == midnight - 100);
    world.hour(30, 1, 1);
    EXPECT(first_day_checked(world.history, los_angeles(), midnight - 100) == midnight + kDaySeconds);
    EXPECT(first_day_checked(world.history, los_angeles(), midnight + 31 * kHourSeconds) == midnight + 31 * kHourSeconds);
    world.history.hourly.grid = kOne;
    EXPECT(first_day_checked(world.history, los_angeles(), midnight - 100) == midnight - 100);
}

}

int main() {
    test_nothing_pulled_yet();
    test_the_tolerance_and_the_kinds();
    test_what_cannot_be_compared();
    test_days_and_hours_are_newest_first();
    test_no_more_than_200_hours_are_listed();
    test_home();
    test_the_first_day();
}
