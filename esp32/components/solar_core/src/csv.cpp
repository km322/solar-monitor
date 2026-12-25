#include "solar/csv.hpp"

#include <cstdio>

#include "solar/number.hpp"

namespace solar {
namespace {

void put_kwh(Out& out, bool known, Micro kwh) {
    out.put(',');
    if (known) out.put(json_number(kwh, 6).view());
}

void put_flag(Out& out, bool value) { out.put(value ? ",true" : ",false"); }

}

bool CsvExport::parse_name(std::string_view name, Kind& kind) {
    kind = name == "hours.csv" ? Kind::kHours : Kind::kPanelDays;
    return kind == Kind::kHours || name == "panel-days.csv";
}

void CsvExport::write_header(Out& out) const {
    out.put(kind_ == Kind::kHours ? "start,solar_kwh,home_kwh,grid_kwh,estimated,complete\r\n"
                                  : "date,serial,kwh,estimated\r\n");
}

bool CsvExport::write_day(Out& out) {
    const DayRecord* day = history_.next_day(after_);
    if (!day) return false;
    kind_ == Kind::kHours ? write_hours(out, *day) : write_panels(out, *day);
    return true;
}

void CsvExport::write_hours(Out& out, const DayRecord& day) const {
    for (int i = 0; i < day.totals.hours; ++i) {
        const HourRecord& hour = day.hours[i];
        if (!(hour.flags & (kHourSolar | kHourHome | kHourGrid))) continue;
        const Time start = Time{day.totals.start} + i * kHourSeconds;
        const LocalTime local = zone_.local(start);
        const int offset = zone_.offset(start) / kHourSeconds;
        char clock[24];
        std::snprintf(clock, sizeof clock, "T%02d:00:00%c%02d:00", local.hour, offset < 0 ? '-' : '+',
                      offset < 0 ? -offset : offset);
        out.put(to_iso(local.date).view());
        out.put(clock);
        put_kwh(out, hour.flags & kHourSolar, hour.solar);
        put_kwh(out, hour.flags & kHourHome, hour.home);
        put_kwh(out, hour.flags & kHourGrid, hour.grid);
        put_flag(out, hour.flags & kHourEstimated);
        put_flag(out, hour.flags & kHourFull);
        out.put("\r\n");
    }
}

void CsvExport::write_panels(Out& out, const DayRecord& day) const {
    const Time start = day.totals.start;
    const DateText date = to_iso(zone_.date(start + 12 * kHourSeconds));
    const Time end = start + day.totals.hours * kHourSeconds;
    for (int i = 0; i < history_.panel_count(); ++i) {
        const PanelInfo panel = history_.panel(i);
        const PanelDayRecord& record = day.panels[panel.id];
        if (!record.reported || panel.first_seen >= end) continue;
        out.put(date.view());
        out.put(',');
        out.put(panel.serial);
        put_kwh(out, record.known, record.energy);
        put_flag(out, record.estimated);
        out.put("\r\n");
    }
}

}
