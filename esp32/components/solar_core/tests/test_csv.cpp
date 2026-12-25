#include "solar/csv.hpp"

#include "expect.hpp"
#include "fake_history.hpp"
#include "text_sink.hpp"

using namespace solar;

namespace {

constexpr uint32_t kClocksBack = 1'793'516'400;

std::string download(const FakeHistory& history, CsvExport::Kind kind) {
    TextSink sink;
    Out out(sink);
    CsvExport csv(history, *TimeZone::find("America/Los_Angeles"), kind);
    csv.write_header(out);
    while (csv.write_day(out)) {
    }
    out.finish();
    return sink.text;
}

DayRecord day_with_25_hours() {
    DayRecord day;
    day.totals.start = kClocksBack;
    day.totals.hours = 25;
    day.hours[1] = {1'500'000, 250'000, -1'250'000, 0,
                    kHourSolar | kHourHome | kHourGrid | kHourGridDerived | kHourFull};
    day.hours[2] = {0, 50, 0, 0, kHourHome | kHourEstimated};
    day.panels[1] = {1'234'567, 0, true, true, false};
    day.panels[2] = {0, 0, true, false, true};
    return day;
}

FakeHistory history_with_panels() {
    FakeHistory history;
    history.days.push_back(day_with_25_hours());
    for (const char* serial : {"E1", "E2", "E3"}) {
        PanelInfo panel;
        panel.id = static_cast<uint8_t>(history.panels.size());
        panel.serial = serial;
        history.panels.push_back(panel);
    }
    return history;
}

void test_hours() {
    EXPECT(download(history_with_panels(), CsvExport::Kind::kHours) ==
           "start,solar_kwh,home_kwh,grid_kwh,estimated,complete\r\n"
           "2026-11-01T01:00:00-07:00,1.5,0.25,-1.25,false,true\r\n"
           "2026-11-01T01:00:00-08:00,,5e-05,,true,false\r\n");
}

void test_panel_days() {
    FakeHistory history = history_with_panels();
    EXPECT(download(history, CsvExport::Kind::kPanelDays) ==
           "date,serial,kwh,estimated\r\n2026-11-01,E2,1.234567,false\r\n2026-11-01,E3,,true\r\n");
    history.panels[1].first_seen = kClocksBack + 25 * 3600;
    EXPECT(download(history, CsvExport::Kind::kPanelDays) ==
           "date,serial,kwh,estimated\r\n2026-11-01,E3,,true\r\n");
}

/// A day stored in New York, downloaded after the time zone was changed to Los Angeles.
void test_a_day_of_another_time_zone() {
    FakeHistory history = history_with_panels();
    DayRecord& day = history.days[0];
    day.totals.start -= 3 * 3600;
    day.hours[3] = day.hours[1];
    EXPECT(download(history, CsvExport::Kind::kHours) ==
           "start,solar_kwh,home_kwh,grid_kwh,estimated,complete\r\n"
           "2026-10-31T22:00:00-07:00,1.5,0.25,-1.25,false,true\r\n"
           "2026-10-31T23:00:00-07:00,,5e-05,,true,false\r\n"
           "2026-11-01T00:00:00-07:00,1.5,0.25,-1.25,false,true\r\n");
    history.panels[1].first_seen = kClocksBack + 12 * 3600;
    EXPECT(download(history, CsvExport::Kind::kPanelDays) ==
           "date,serial,kwh,estimated\r\n2026-11-01,E2,1.234567,false\r\n2026-11-01,E3,,true\r\n");
}

void test_names() {
    CsvExport::Kind kind;
    EXPECT(CsvExport::parse_name("hours.csv", kind) && kind == CsvExport::Kind::kHours);
    EXPECT(CsvExport::parse_name("panel-days.csv", kind) && kind == CsvExport::Kind::kPanelDays);
    EXPECT(!CsvExport::parse_name("days.csv", kind));
}

}

int main() {
    test_hours();
    test_panel_days();
    test_a_day_of_another_time_zone();
    test_names();
}
