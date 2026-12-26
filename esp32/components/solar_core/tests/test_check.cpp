#include "expect.hpp"
#include "fake_history.hpp"
#include "fake_pvs.hpp"
#include "fake_store.hpp"
#include "solar/check.hpp"
#include "text_sink.hpp"

using namespace solar;

namespace {

const std::string kHost = "192.168.1.50";
constexpr Time kNow = 1'794'476'745;

struct World {
    World() {
        pvs.devices[kHost] = fixture_device();
        logger.begin(Host(kHost), Serial("T0001"));
    }

    Device& device() { return pvs.devices[kHost]; }
    /// Takes away every variable that starts like this.
    void forget(const std::string& start) {
        Vars& vars = device().vars;
        for (auto item = vars.begin(); item != vars.end();) {
            item = item->first.rfind(start, 0) == 0 ? vars.erase(item) : std::next(item);
        }
    }

    std::string check() {
        const CheckTools tools{client,
                               pvs,
                               pvs,
                               clock,
                               logger,
                               history,
                               lock,
                               *TimeZone::find("America/Denver"),
                               readings,
                               configured,
                               Serial("T0001"),
                               card};
        return json_text([&](Json& json) { run_check(tools, json); });
    }

    FakeClock clock;
    FakeLock lock;
    FakePvs pvs{clock, lock};
    PvsClient client{pvs, clock};
    FakeStore store{lock};
    Readings readings;
    Logger logger{client, pvs, pvs, store, clock, readings, lock};
    FakeHistory history;
    Host configured{kHost};
    const CardStatus* card = nullptr;
};

void expect_has(const std::string& answer, std::string_view part) {
    if (answer.find(part) == std::string::npos) std::fprintf(stderr, "%s\n", answer.c_str());
    EXPECT(answer.find(part) != std::string::npos);
}

void test_everything_works() {
    World world;
    world.logger.poll();
    world.clock.time = kNow;
    const std::string answer = world.check();
    EXPECT(answer.rfind(R"~({"steps": [{"title": "Finding the PVS", "items": [{"kind": "ok", "text": "Using address )~",
                        0) == 0);
    expect_has(answer,
               R"~("title": "Identifying it (no password sent)", "items": [{"kind": "ok", "text": "PVS6, serial )~"
               R"~(ZT000000000000*****, software 2025.09.04.61845"}, {"kind": "ok", "text": "Firmware build )~"
               R"~(61845 supports the local API"}]})~");
    expect_has(answer, "Logged in; PVS has been running for 4.5 hours");
    expect_has(answer, R"~([{"kind": "reading", "label": "Solar", "value": "2.97 kW"}, {"kind": "reading", "label": )~"
                       R"~("Home usage", "value": "1.52 kW"}, {"kind": "reading", "label": "Grid", "value": )~"
                       R"~("1.45 kW sending to the grid"}, {"kind": "reading", "label": "Reading time", "value": )~"
                       R"~("2026-11-12 02:45:45 (0 min ago)"}, {"kind": "note", "text": "Lifetime totals:"}, )~"
                       R"~({"kind": "reading", "label": "Solar Production", "value": "11,992.03 kWh"}, )~"
                       R"~({"kind": "reading", "label": "Home Consumption", "value": "6,148.97 kWh"}, )~"
                       R"~({"kind": "reading", "label": "Net Grid Usage", "value": "5,843.06 kWh (Export)"}, )~"
                       R"~({"kind": "ok", "text": "Numbers add up (solar + grid = home usage)"}])~");
    expect_has(answer, "Consumption meter PVS6M00000001c (home usage and grid can be shown)");
    expect_has(answer, R"~([{"kind": "ok", "text": "2 panels reporting (latest reading 2026-11-12 02:45)"}, {"kind": )~"
                       R"~("panels", "rows": [{"number": 1, "serial": "E00000000000001", "watts": 381.52, )~"
                       R"~("lifetime_kwh": 5279.367676, "temp_c": 56.0, "last_report": 1794476700, "older": false}, )~"
                       R"~({"number": 2, )~");
    expect_has(answer, R"~("older": false}], "total_w": 764.66}]}], "ran_at": 1794476746, "seconds": 0.7, )~"
                       R"~("practice": false, "failures": 0, "warnings": 0, "finished": true, "tips": [], "logger": )~"
                       R"~({"running": true, "address": "192.168.1.50", "failures_in_a_row": 0, "polls": )~"
                       R"~({"ts": 1794476745, "ok": true, "error": null, "last_good": 1794476745}, )~"
                       R"~("home_below_zero": null}})~");
}

void test_warnings() {
    const struct {
        std::map<std::string, std::string> vars;
        std::vector<const char*> texts;
    } kCases[] = {
        {{{"/sys/livedata/site_load_p", "-0.25"}, {"/sys/livedata/net_p", "0.004"}},
         {"Home usage reads below zero (-0.25 kW).", "\"0.00 kW (not buying or sending)\"",
          "Solar + grid differs from home usage by 3.23 kW (meter setup may be unusual)"}},
        {{{"/sys/livedata/net_p", "nan"}, {"/sys/livedata/ess_p", "1.005"}, {"/sys/livedata/net_en", "2"}},
         {"Some live values are missing", "\"label\": \"Grid\", \"value\": \"n/a\"",
          "\"Battery\", \"value\": \"1.00 kW\"", "2.00 kWh (Import)"}},
        {{{"/sys/devices/meter/0/sn", "x"}, {"/sys/devices/meter/0/prodMdlNm", "x"}}, {"No production meter found."}},
        {{{"/sys/devices/meter/1/sn", "x"}, {"/sys/devices/meter/1/prodMdlNm", "x"}},
         {"No consumption meter: the dashboard can show solar only, not home usage or grid."}},
        {{{"/sys/devices/inverter/0/msmtEps", "2026-11-12T09:15:00Z"}, {"/sys/devices/inverter/0/p3phsumKw", "nan"}},
         {"1 panel(s) have an older reading than the rest: E00000000000001", "\"watts\": null", "\"older\": true"}},
        {{{"/sys/devices/inverter/0/msmtEps", "2026-11-11T21:45:00Z"},
          {"/sys/devices/inverter/1/msmtEps", "2026-11-11T21:45:00Z"}},
         {"latest reading 2026-11-11 14:45", "The panel data is from 12.0 hours ago, so it is not current."}},
        {{{"/sys/devices/inverter/0/msmtEps", "2026-11-08T09:45:00Z"},
          {"/sys/devices/inverter/1/msmtEps", "2026-11-08T09:45:00Z"}},
         {"The panel data is from 4 days ago, so it is not current."}},
        {{{"/sys/info/sw_rev", "TBD"}}, {"Could not confirm the firmware build from 'TBD'; continuing."}},
    };
    for (const auto& [vars, texts] : kCases) {
        World world;
        for (const auto& [name, value] : vars) world.device().vars[name] = value;
        const std::string answer = world.check();
        for (const char* text : texts) expect_has(answer, text);
        expect_has(answer, "\"failures\": 0");
        expect_has(answer, "\"finished\": true, \"tips\": []");
    }
    World late;
    late.device().clock_error = -20 * 60;
    expect_has(late.check(), "The live reading is 20 min ago; the PVS may not be updating it.");
}

void test_no_panels() {
    World world;
    world.forget("/sys/devices/inverter/");
    expect_has(world.check(), "The system is producing but no panels reported. Try again in 5 minutes.");
    world.device().vars["/sys/livedata/pv_p"] = "0";
    expect_has(world.check(), "No panels reporting. This is normal at night; run again in daylight.");
}

void test_no_live_data() {
    World world;
    world.forget("/sys/livedata/");
    const std::string answer = world.check();
    expect_has(answer, R"~("title": "Right now (whole system)", "items": [{"kind": "fail", "text": "No live data )~"
                       R"~(returned."}]}, {"title": "Meters")~");
    expect_has(answer, R"~("failures": 1, "warnings": 0, "finished": true)~");
}

/// The step the test ends in, with one failure, and what it says.
void expect_stop(World& world, const char* last_step, const char* text) {
    const std::string answer = world.check();
    expect_has(answer, text);
    const std::string title = std::string(R"("title": ")") + last_step + "\"";
    EXPECT(answer.rfind("\"title\"") == answer.rfind(title));
    expect_has(answer, R"~("failures": 1, )~");
    expect_has(answer, R"~("finished": false, "tips": ["To change the Wi-Fi network)~");
}

void test_where_it_stops() {
    World world;
    world.device().next_statuses = {0, 404};
    expect_stop(world, "Logging in", "Reading data failed: PVS returned HTTP 404");
    world.device().next_statuses = {500, 500};
    expect_stop(world, "Logging in", "Login problem: PVS returned HTTP 500");
    world.device().next_statuses = {400, 400};
    expect_stop(world, "Logging in", "logged in, but the PVS did not accept the session. The password is the last 5");
    world.device().login_works = false;
    expect_stop(world, "Logging in",
                "the PVS rejected the login (check the serial number). The password is the last 5");
    world.device().serial = "ZT000000000000T0002";
    expect_stop(world, "Identifying it (no password sent)", "This PVS's serial (ZT000000000000*****) does not match");
    world.device().vars["/sys/info/sw_rev"] = "2024.1.61839";
    expect_stop(world, "Identifying it (no password sent)",
                "Firmware build 61839 is older than the local API needs (PVS6");
    world.device().vars["/sys/info/model"] = "Printer";
    expect_stop(world, "Identifying it (no password sent)",
                "The device at 192.168.1.50 is not a PVS (model 'Printer').");
    for (const auto& [status, text] :
         {std::pair(403, "This usually means old firmware"), std::pair(500, "Its data service may be stuck"),
          std::pair(404, "It answered, but not like a PVS: PVS returned HTTP 404")}) {
        world.device().always_status = status;
        expect_stop(world, "Identifying it (no password sent)", text);
    }
    world.pvs.devices.clear();
    expect_stop(world, "Reaching it", "No answer from 192.168.1.50.");
}

void test_a_second_try_keeps_the_other_parts() {
    for (const std::deque<int>& statuses : {std::deque<int>{0, 0, 500}, {0, 0, 0, 500}}) {
        World world;
        world.device().next_statuses = statuses;
        expect_has(world.check(), R"~("failures": 0, "warnings": 0, "finished": true)~");
        EXPECT(world.device().next_statuses.empty());
    }
}

void test_search() {
    World world;
    world.configured = {};
    expect_has(world.check(), "Found a PVS at 192.168.1.50");
    world.device().serial = "ZT000000000000T0002";
    expect_stop(world, "Finding the PVS",
                "does not match the configured serial: 192.168.1.50 (serial ZT000000000000*****).");
    world.pvs.devices.clear();
    expect_stop(world, "Finding the PVS", "No PVS found on this network.");
}

void test_card() {
    World world;
    EXPECT(world.check().find("SD card") == std::string::npos);
    CardStatus status;
    world.card = &status;
    status.free_bytes = 29'860'000'000;
    for (const auto& [state, item] :
         {std::pair(CardState::kStarting, R"("note", "text": "The board is still looking at the card."}])"),
          std::pair(CardState::kSaving, R"("ok", "text": "Every reading is saved on the card. 29.9 GB free"}])"),
          std::pair(CardState::kNoCard, R"("warn", "text": "No card found.)"),
          std::pair(CardState::kWrongFormat, R"("warn", "text": "The card can't be read. Format it as FAT32)"),
          std::pair(CardState::kFull, R"("warn", "text": "The card is full.)"),
          std::pair(CardState::kFailing, R"("warn", "text": "The card doesn't take the readings.)")}) {
        status.state = state;
        expect_has(world.check(), std::string(R"({"title": "SD card", "items": [{"kind": )") + item);
    }
    world.pvs.devices.clear();
    expect_stop(world, "SD card", "No answer from 192.168.1.50.");
}

void test_leaves_the_logger_its_address() {
    World world;
    world.store.host = Host("192.168.1.77");
    world.logger.begin(world.configured, Serial("T0001"));
    expect_has(world.check(), "Using address 192.168.1.50");
    EXPECT(world.client.host().view() == "192.168.1.77");
}

void test_logger_status() {
    World world;
    world.pvs.devices.clear();
    world.logger.poll();
    world.clock.time = kNow - 1;
    world.history.below_zero = BelowZero{3, -250'000, kNow - 60};
    expect_has(world.check(),
               R"~("failures_in_a_row": 1, "polls": {"ts": 1794476745, "ok": false, "error": )~"
               R"~("PVSUnreachable: could not talk to the PVS at 192.168.1.50", "last_good": null}, )~"
               R"~("home_below_zero": {"count": 3, "lowest_kw": -0.25, "last_ts": 1794476685, "days": 7, )~"
               R"~("explanation": "A home can't use less than nothing)~");
    EXPECT(world.history.below_zero_since == world.clock.time - 7 * 86'400);
}

void test_many_panels() {
    World world;
    for (int index = 0; index < kMaxPanels; ++index) {
        const std::string prefix = "/sys/devices/inverter/" + std::to_string(index) + "/";
        world.device().vars[prefix + "sn"] = "E" + std::string(20, '0') + std::to_string(10 + index);
        world.device().vars[prefix + "msmtEps"] = index ? "2026-11-12T09:40:00Z" : "2026-11-12T09:45:00Z";
    }
    const std::string answer = world.check();
    expect_has(answer, "63 panel(s) have an older reading than the rest: E0000000000000000000011, ");
    expect_has(answer, ", E0000000000000000000073\"}]}]");
}

}

int main() {
    test_everything_works();
    test_warnings();
    test_no_panels();
    test_no_live_data();
    test_where_it_stops();
    test_a_second_try_keeps_the_other_parts();
    test_search();
    test_card();
    test_leaves_the_logger_its_address();
    test_logger_status();
    test_many_panels();
}
