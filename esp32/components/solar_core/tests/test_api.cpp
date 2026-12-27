#include "solar/api.hpp"

#include <string>

#include "expect.hpp"
#include "fake_history.hpp"
#include "text_sink.hpp"

using namespace solar;

namespace {

constexpr Time kClocksBack = 1'793'516'400;
constexpr Time kNow = kClocksBack + 13 * 3600;
constexpr Date kToday{2026, 11, 1};

ApiContext context(const HistoryReader& history, const PollStatus& polls = {}, Time now = kNow) {
    return {history, *TimeZone::find("America/Los_Angeles"), polls, "Test Home", now};
}

FakeHistory history_with_a_reading() {
    FakeHistory history;
    history.first = kClocksBack - 7 * 3600 * 24;
    history.reading = StoredReading{kNow - 60, {}};
    history.hourly.solar = kOne;
    history.hourly.home = 2 * kOne;
    return history;
}

bool has(const std::string& text, std::string_view part) { return text.find(part) != std::string::npos; }

void test_query() {
    const auto parsed = [](std::string_view query) {
        HistoryQuery result;
        const char* error = parse_history_query(query, kToday, result);
        return error ? std::string(error)
                     : std::to_string(static_cast<int>(result.range)) + " " + to_iso(result.anchor).c_str();
    };
    EXPECT(parsed("") == "0 2026-11-01");
    EXPECT(parsed("range=&date=") == "0 2026-11-01");
    EXPECT(parsed("range=year") == "3 2026-11-01");
    EXPECT(parsed("date=2026-06-01&range=week") == "1 2026-06-01");
    EXPECT(parsed("date=2030-01-01") == "0 2026-11-01");
    EXPECT(parsed("date=2000-01-01") == "0 2000-01-01");
    EXPECT(parsed("date=1999-12-31") == "date must be on or after 2000-01-01");
    EXPECT(parsed("range=decade&date=x") == "date must be YYYY-MM-DD");
    EXPECT(parsed("date=2026-06-01-and-some-more") == "date must be YYYY-MM-DD");
    EXPECT(parsed("range=decade") == "range must be one of day, week, month, year, lifetime");
    EXPECT(parsed("range=a-word-that-is-too-long") == "range must be one of day, week, month, year, lifetime");
}

void test_live_sentences() {
    const auto live = [](std::optional<Micro> solar, std::optional<Micro> grid, std::optional<Micro> home) {
        return json_text([&](Json& json) { write_live(json, LiveReading{5, solar, grid, home}); });
    };
    EXPECT(json_text([](Json& json) { write_live(json, std::nullopt); }) == R"({"ok": false})");
    EXPECT(live(1'500'000, -1'000'000, 500'000) ==
           R"({"ok": true, "ts": 5, "state": "producing", )"
           R"("message": "Solar is powering your home and exporting to the grid.", "solar_kw": 1.5, )"
           R"("home_kw": 0.5, "grid_kw": 1.0, "grid_direction": "exporting", "home_below_zero": false})");
    EXPECT(has(live(50'001, 50'001, kOne), "The rest is coming from the grid."));
    EXPECT(has(live(50'001, 50'000, kOne), R"("Solar is powering your home.", )"));
    EXPECT(has(live(50'001, 50'000, kOne), R"("grid_direction": "idle")"));
    EXPECT(has(live(kOne, std::nullopt, std::nullopt), R"("Your panels are producing power.", )"));
    EXPECT(has(live(-5, std::nullopt, std::nullopt), "They will start again when the sun is up."));
    EXPECT(has(live(-5, std::nullopt, std::nullopt), R"("solar_kw": 0.0, "home_kw": null)"));
    EXPECT(has(live(50'000, kOne, kOne), "Your home is using power from the grid."));
    EXPECT(has(live(0, -kOne, -100'001), "Your panels are resting. The home and grid readings look wrong"));
    EXPECT(has(live(kOne, -kOne, -100'001), "Your panels are producing power. The home and grid readings look wrong"));
    EXPECT(has(live(0, -kOne, -100'000), R"("home_below_zero": false)"));
}

void test_now_without_a_reading() {
    const FakeHistory empty;
    const auto now = [&](const PollStatus& polls) {
        return json_text([&](Json& json) { write_now(json, context(empty, polls)); });
    };
    PollStatus polls;
    EXPECT(has(now(polls), R"("state": "waiting")"));
    polls.last = kNow;
    EXPECT(has(now(polls), R"("state": "offline")"));
    polls.ok = true;
    EXPECT(has(now(polls), R"("state": "waiting")"));
}

void test_now_gets_old() {
    const FakeHistory history = history_with_a_reading();
    const auto after = [&](int seconds) {
        return json_text([&](Json& json) { write_now(json, context(history, {}, kNow - 60 + seconds)); });
    };
    EXPECT(has(after(1'200), R"("state": "resting")"));
    EXPECT(has(after(1'201), R"("state": "offline", "message": null)"));
    EXPECT(has(after(86'400), R"("message": null)"));
    EXPECT(has(after(86'401), "breaker off for 30 seconds"));
}

void test_day_with_25_hours() {
    const FakeHistory history = history_with_a_reading();
    const std::string day =
        json_text([&](Json& json) { write_history(json, context(history), {Range::kDay, kToday}); });
    EXPECT(has(day, R"("title": "Sunday, November 1, 2026", "prev": "2026-10-31", "next": null)"));
    size_t hours = 0;
    for (size_t at = day.find("\"label\""); at != std::string::npos; at = day.find("\"label\"", at + 1)) ++hours;
    EXPECT(hours == 25);
    EXPECT(has(day, R"("label": "12 AM", "start": 1793516400, "end": 1793520000)"));
    EXPECT(has(day, R"("label": "1 AM", "start": 1793523600)"));
    EXPECT(has(day, R"("totals": {"production": 25.0, "consumption": 50.0, "net": null, "energy_mix": 50})"));
}

void test_titles_and_neighbours() {
    const FakeHistory history = history_with_a_reading();
    const auto answer = [&](Range range, Date anchor) {
        return json_text([&](Json& json) { write_history(json, context(history), {range, anchor}); });
    };
    EXPECT(has(answer(Range::kWeek, {2026, 10, 31}), R"("title": "Oct 25 - Oct 31, 2026", "prev": null, )"
                                                     R"("next": "2026-11-07")"));
    EXPECT(has(answer(Range::kWeek, kToday), R"("prev": "2026-10-25", "next": null)"));
    EXPECT(has(answer(Range::kMonth, {2026, 10, 31}), R"("title": "October 2026", "prev": null, )"
                                                      R"("next": "2026-11-01")"));
    EXPECT(has(answer(Range::kYear, kToday), R"("title": "2026", "prev": null, "next": null)"));
    EXPECT(has(answer(Range::kLifetime, kToday), R"("title": "Since the logger started", "prev": null, "next": null)"));
}

void test_months_by_week() {
    FakeHistory history = history_with_a_reading();
    const auto month = [&](Date anchor) {
        return json_text([&](Json& json) { write_history(json, context(history), {Range::kMonth, anchor}); });
    };
    const auto weeks = [&](Date anchor) {
        const std::string text = month(anchor);
        const std::string_view key = R"("label": ")";
        std::string labels;
        for (size_t at = text.find(key); at != std::string::npos; at = text.find(key, at + 1)) {
            const size_t from = at + key.size();
            labels += text.substr(from, text.find('"', from) - from) + " ";
        }
        return labels;
    };
    EXPECT(weeks({2026, 8, 1}) == "1 2-8 9-15 16-22 23-29 30-31 ");
    EXPECT(weeks({2026, 2, 14}) == "1-7 8-14 15-21 22-28 ");
    EXPECT(weeks({2026, 12, 31}) == "1-5 6-12 13-19 20-26 27-31 ");
    const std::string clocks_back = month(kToday);
    EXPECT(has(clocks_back, R"("label": "1-7", "start": 1793516400, "end": 1794124800, "production": 169.0)"));
    EXPECT(has(clocks_back, R"("totals": {"production": 721.0)"));
    EXPECT(has(clocks_back, R"("scale": {"max_kwh": 338.0})"));
    for (int i = 0; i < 25; ++i) history.panels.push_back({});
    EXPECT(has(month(kToday), R"("scale": {"max_kwh": 338.0})"));
    history.panels.push_back({});
    EXPECT(has(month(kToday), R"("scale": {"max_kwh": 349.44})"));
}

void test_panels() {
    FakeHistory history = history_with_a_reading();
    const auto panels = [&] { return json_text([&](Json& json) { write_panels(json, context(history)); }); };
    EXPECT(has(panels(), R"({"state": "waiting", "panels": [], "total_power_w": null)"));
    PanelInfo panel;
    panel.serial = "E1";
    panel.last.measured = static_cast<uint32_t>(kNow - 60);
    panel.last.power_kw = 250'000;
    history.panels.push_back(panel);
    history.panel_today = {std::nullopt, false, true};
    EXPECT(panels() == R"({"state": "resting", "panels": [{"sn": "E1", "number": 1, "power_w": 0, "today_kwh": null, )"
                       R"("status": "resting"}], "total_power_w": 0.0, "today_kwh": 0.0, "updated": 1793563140, )"
                       R"("last_site_update": 1793563140, "scale": {"power_w_max": 320.0, "today_kwh_max": 1.92}})");
    history.reading->site.solar_kw = kOne;
    EXPECT(has(panels(), R"("power_w": 250.0, "today_kwh": null, "status": "green")"));
}

void test_panel_detail() {
    FakeHistory history = history_with_a_reading();
    PanelInfo panel;
    panel.serial = "E1";
    panel.first_seen = kClocksBack - 2 * 86'400;
    panel.last.temp_c10 = 355;
    panel.last.dc_volts10 = 577;
    history.panel_today = {kOne, false, true};
    history.readings.resize(3);
    for (uint32_t i = 0; i < 3; ++i) {
        history.readings[i].panel_count = 2;
        history.readings[i].panels[0].id = 7;
        history.readings[i].panels[1].measured = kClocksBack - 300 + i * 300;
    }
    history.readings[1].panels[1].power_kw = 250'000;
    const std::string detail = json_text([&](Json& json) { write_panel(json, context(history), panel); });
    EXPECT(has(detail, R"({"sn": "E1", "model": null, )"));
    EXPECT(has(detail, R"("daily": [{"date": "2026-10-26", "label": "Mon", "kwh": 1.0, "estimated": false}, )"));
    EXPECT(has(detail, R"("seven_day_average_kwh": 1.0, )"));
    EXPECT(has(detail, R"("today_curve": [{"t": 1793516400, "w": 250.0}, {"t": 1793516700, "w": 0.0}], )"));
    EXPECT(has(detail, R"("peak_w_today": 250.0, "details": {"lifetime_kwh": null, "temp_c": 35.5, "dc_volts": 57.7}})"));
}

}

int main() {
    test_query();
    test_live_sentences();
    test_now_without_a_reading();
    test_now_gets_old();
    test_day_with_25_hours();
    test_titles_and_neighbours();
    test_months_by_week();
    test_panels();
    test_panel_detail();
}
