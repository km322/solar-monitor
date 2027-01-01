#pragma once

#include "solar/api.hpp"

namespace solar {

/// GET /api/pge: PG&E's hours side by side with the PVS's, by the rules of solar_monitor/api/pge_view.py but without
/// money. Only hours the PVS measured itself are compared. Needs the lock, and a context with the check.
void write_pge_report(Json& json, const ApiContext& context);

/// What Home warns about, for /api/now: hours of the last 7 days that don't match, and trouble with the pulls. Null
/// while the check is off.
void write_pge_check(Json& json, const ApiContext& context);

/// `since`, or the midnight before the PVS's first grid reading if that is later: PG&E's hours from before then have
/// nothing to be compared with.
Time first_day_checked(const HistoryReader& history, const TimeZone& zone, Time since);

}
