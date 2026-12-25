#pragma once

#include <string_view>

#include "solar/history.hpp"
#include "solar/json.hpp"
#include "solar/timezone.hpp"

namespace solar {

/// A download of everything that is kept for years, for a backup or a spreadsheet. It is written a day
/// (at most 3 KB) at a time, so that a slow browser never holds the lock for long.
class CsvExport {
   public:
    enum class Kind : uint8_t { kHours, kPanelDays };
    /// From the last part of the address: "hours.csv" or "panel-days.csv".
    static bool parse_name(std::string_view name, Kind& kind);

    CsvExport(const HistoryReader& history, const TimeZone& zone, Kind kind)
        : history_(history), zone_(zone), kind_(kind) {}
    void write_header(Out& out) const;
    /// False after the last day. Needs the lock.
    bool write_day(Out& out);

   private:
    void write_hours(Out& out, const DayRecord& day) const;
    void write_panels(Out& out, const DayRecord& day) const;

    const HistoryReader& history_;
    const TimeZone& zone_;
    Kind kind_;
    Time after_ = 0;
};

}
