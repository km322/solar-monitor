#pragma once

#include <string_view>

#include "solar/history.hpp"
#include "solar/json.hpp"
#include "solar/timezone.hpp"

namespace solar {

/// A download of all stored days, written a day (at most 3 KB) at a time: a slow browser never holds the lock for long.
class CsvExport {
   public:
    enum class Kind : uint8_t { kHours, kPanelDays };
    /// "hours.csv" or "panel-days.csv"; false for any other name.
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
