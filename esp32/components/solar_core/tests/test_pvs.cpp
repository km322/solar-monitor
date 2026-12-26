#include <string>

#include "expect.hpp"
#include "fixtures.hpp"
#include "solar/pvs.hpp"

using namespace solar;

namespace {

constexpr Time kMeasured = 1'794'476'700;
constexpr Time kLiveTime = 1'775'820'600;

struct Collected {
    Readings readings;
    Identity identity;
    std::optional<Micro> uptime_s;
};
Collected g_collected;

void collect(std::string_view reply, size_t cut) {
    g_collected.readings.clear();
    g_collected.identity = {};
    ReadingsCollector collector(g_collected.readings, g_collected.identity);
    VarsParser parser(collector);
    EXPECT(parser.feed(reply.substr(0, cut)) && parser.feed(reply.substr(cut)) && parser.finish());
    g_collected.readings.sort_panels();
    g_collected.uptime_s = collector.uptime_s;
}

void collect(const Vars& vars) { collect(vars_reply(vars), 0); }

void expect_panel(const PanelReading& panel, const char* serial, int32_t power, Micro lifetime, int temp, int volts) {
    EXPECT(panel.serial.view() == serial);
    EXPECT(panel.model.view() == "AC_Module_Type_H");
    EXPECT(panel.measured == kMeasured);
    EXPECT(panel.power_kw == power);
    EXPECT(panel.lifetime_kwh == lifetime);
    EXPECT(panel.temp_c10 == temp);
    EXPECT(panel.dc_volts10 == volts);
}

void expect_pvs6() {
    const auto& [readings, identity, uptime] = g_collected;
    EXPECT(identity.serial.view() == "ZT000000000000T0001");
    EXPECT(identity.model.view() == "PVS6" && identity.is_pvs());
    EXPECT(identity.software.view() == "2025.09.04.61845");
    EXPECT(uptime == 16'102'150'000);
    EXPECT(readings.live.found == 0);
    EXPECT(readings.panel_count == 2);
    expect_panel(readings.panels[0], "E00000000000001", 381'520, 5'279'367'676, 560, 579);
    expect_panel(readings.panels[1], "E00000000000002", 383'140, 5'461'535'645, 590, 581);
    EXPECT(readings.meters.count == 2);
    EXPECT(readings.meters.production()->serial.view() == "PVS6M00000001p");
    EXPECT(readings.meters.consumption()->serial.view() == "PVS6M00000001c");
    const std::optional<SiteReading> site = site_reading(readings, kMeasured);
    EXPECT(site && site->source == Source::kMeters && site->pvs_time == kMeasured);
    EXPECT(site->solar_kw == 1'563'689 && site->grid_kw == 239'190 && site->home_kw == 1'802'879);
    EXPECT(site->solar_kwh == 17'898'560'547 && site->grid_kwh == 2'775'040'039 && site->home_kwh == 20'673'600'586);
}

void expect_livedata() {
    const Readings& readings = g_collected.readings;
    EXPECT(readings.live.found == 12);
    EXPECT(!readings.live.battery_kw);
    const std::optional<SiteReading> site = site_reading(readings, kLiveTime + 45);
    EXPECT(site && site->source == Source::kLivedata && site->pvs_time == kLiveTime);
    EXPECT(site->solar_kw == 2'971'486 && site->grid_kw == -1'447'360 && site->home_kw == 1'524'126);
    EXPECT(site->solar_kwh == 11'992'030'273 && site->grid_kwh == -5'843'060'059 && site->home_kwh == 6'148'970'215);
}

void test_fixtures_cut_at_every_byte() {
    const struct {
        const char* name;
        void (*expect)();
    } kFixtures[] = {{"pvs6.json", expect_pvs6}, {"livedata_pv_only.json", expect_livedata}};
    for (const auto& [name, expect] : kFixtures) {
        const std::string object = fixture(name);
        VarsMap sink;
        VarsParser parser(sink);
        EXPECT(parser.feed(object));
        for (const std::string& reply : {object, vars_reply(sink.vars, true)}) {
            for (size_t cut = 0; cut <= reply.size(); ++cut) {
                collect(reply, cut);
                expect();
            }
        }
    }
}

void test_which_site_values_are_used() {
    Vars vars = {{"/sys/livedata/time", "1000000"}, {"/sys/livedata/pv_en", "5"}, {"/sys/devices/meter/3/sn", "M1p"}};
    vars["/sys/devices/meter/3/netLtea3phsumKwh"] = "7";
    collect(vars);
    const Readings& readings = g_collected.readings;
    EXPECT(site_reading(readings, 1'000'000 + 1200)->solar_kwh == 5 * kOne);
    EXPECT(site_reading(readings, 1'000'000 - 1200)->solar_kwh == 5 * kOne);
    EXPECT(site_reading(readings, 1'000'000 + 1201)->solar_kwh == 7 * kOne);
    EXPECT(!site_reading(readings, 1'000'000 + 1201)->home_kwh);
    vars["/sys/livedata/pv_en"] = "nan";
    collect(vars);
    EXPECT(site_reading(readings, 1'000'000)->solar_kwh == 7 * kOne);
    vars["/sys/devices/meter/3/sn"] = "M1c";
    collect(vars);
    EXPECT(!site_reading(readings, 1'000'000));
}

/// Garbage from the meters counts as missing, one by one and as their sum.
void test_absurd_meter_values() {
    const auto home_kwh = [](const char* solar, const char* grid) {
        collect(Vars{{"/sys/devices/meter/0/sn", "M1p"},
                     {"/sys/devices/meter/0/netLtea3phsumKwh", solar},
                     {"/sys/devices/meter/1/sn", "M1c"},
                     {"/sys/devices/meter/1/netLtea3phsumKwh", grid}});
        return site_reading(g_collected.readings, kMeasured)->home_kwh;
    };
    EXPECT(home_kwh("999999999", "1") == kMaxStored && !home_kwh("999999999", "2"));
    EXPECT(!home_kwh("9e12", "9e12") && !home_kwh("-9e12", "-9e12") && !home_kwh("5", "1000000001"));
}

void test_devices() {
    Vars vars;
    for (int index = 0; index < 70; ++index) {
        const std::string prefix = "/sys/devices/inverter/" + std::to_string(index) + "/";
        vars[prefix + "sn"] = "E" + std::to_string(200 - index);
        vars[prefix + "tHtsnkDegc"] = "-10.25";
        vars[prefix + "vMppt1V"] = "99999";
        vars[prefix + "p3phsumKw"] = "nan";
    }
    vars["/sys/devices/inverter/x/sn"] = "E1";
    vars["/sys/devices/inverter/1"] = "E1";
    vars["/sys/devices/ess/0/sn"] = "E1";
    collect(vars);
    const Readings& readings = g_collected.readings;
    EXPECT(readings.panel_count == kMaxPanels);
    for (int i = 0; i < kMaxPanels; ++i) {
        const PanelReading& panel = readings.panels[i];
        EXPECT(i == 0 || readings.panels[i - 1].serial.view() < panel.serial.view());
        EXPECT(panel.serial.view() == "E" + std::to_string(200 - panel.index));
        EXPECT(panel.temp_c10 == -102 && !panel.dc_volts10 && !panel.power_kw && !panel.measured);
    }
    collect(Vars{});
    EXPECT(readings.panel_count == 0);
}

void test_serials() {
    EXPECT(serial_matches("ZT01234567890Z9999", "ZT01234567890Z9999"));
    EXPECT(serial_matches("ZT01234567890Z9999", " z9999 "));
    EXPECT(!serial_matches("ZT000000000000T0001", "Z9999"));
    EXPECT(!serial_matches("ZT000000000000T0001", "0001"));
    EXPECT(!serial_matches("Z9999", "ZT01234567890Z9999"));
    EXPECT(!serial_matches("", "Z9999") && !serial_matches("ZT000000000000T0001", ""));
    EXPECT(masked_serial(Serial("ZT000000000000T0001")).view() == "ZT000000000000*****");
    EXPECT(masked_serial(Serial("T0001")).view() == "*****" && masked_serial(Serial("T01")).view() == "*****");
}

void test_builds() {
    EXPECT(parse_build("2025.09.04.61845") == 61845 && parse_build(" 61840 ") == 61840);
    EXPECT(!parse_build("") && !parse_build("TBD") && !parse_build("2025.") && !parse_build("1.99999999999"));
}

void test_times() {
    EXPECT(parse_measured("1970-01-01T00:01:00Z") == 60);
    for (const char* text : {" 2026-11-12T09:45:00Z ", "2026-11-12T09:45:00.000Z", "2026-11-12T09:45:00+00:00",
                             "2026-11-12T01:45:00-08:00", "2026-11-12T15:15:00+0530", "2026-11-12 09:45:00"}) {
        EXPECT(parse_measured(text) == kMeasured);
    }
    for (const char* text :
         {"", "garbage", "2026-11-12", "2026-02-30T09:45:00Z", "2026-11-12T24:45:00Z", "2026-11-12T09:45",
          "2026-11-12T09:45:00X", "2026-11-12T09:45:00Z!", "2026-11-12T09:4a:00Z", "1969-12-31T23:59:59Z",
          "9999-12-31T23:59:59Z"}) {
        EXPECT(!parse_measured(text));
    }
    EXPECT(parse_live_time("1794476700") == kMeasured && parse_live_time("1794476700999") == kMeasured);
    EXPECT(parse_live_time("946684800000") == 946'684'800 && !parse_live_time("9999999999999"));
    EXPECT(!parse_live_time("nan") && !parse_live_time("0") && !parse_live_time(""));
}

}

int main() {
    test_fixtures_cut_at_every_byte();
    test_which_site_values_are_used();
    test_absurd_meter_values();
    test_devices();
    test_serials();
    test_builds();
    test_times();
}
