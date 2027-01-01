#pragma once

#include <optional>
#include <string_view>

#include "solar/card.hpp"
#include "solar/history.hpp"
#include "solar/json.hpp"
#include "solar/logger.hpp"
#include "solar/timezone.hpp"

namespace solar {

class PgeHours;
class PgeSync;

struct ApiContext {
    const HistoryReader& history;
    const TimeZone& zone;
    const PollStatus& polls;
    std::string_view site_name;
    Time now;
    /// Null without an SD card reader.
    const CardStatus* card = nullptr;
    /// The roof drawing, which can have the panels' numbers.
    std::string_view roof = {};
    /// Null without a pge.com login.
    const PgeSync* pge = nullptr;
    /// What PG&E counted, for the answers that need it.
    const PgeHours* pge_hours = nullptr;
};

enum class Range : uint8_t { kDay, kWeek, kMonth, kYear, kLifetime };

struct HistoryQuery {
    Range range = Range::kDay;
    Date anchor;
};

/// These two take what comes after the "?" of an address. Null, or the Python app's message for a 400.
const char* parse_date(std::string_view query, Date today, Date& date);
const char* parse_history_query(std::string_view query, Date today, HistoryQuery& parsed);

/// The answers of solar_monitor/api, with the same members in the same order: no money, and "card" with an SD card
/// reader. They read the history while they are written, so they need the lock.
void write_now(Json& json, const ApiContext& context);
void write_live(Json& json, const std::optional<LiveReading>& reading);
void write_history(Json& json, const ApiContext& context, const HistoryQuery& query);
void write_panels(Json& json, const ApiContext& context);
void write_panel(Json& json, const ApiContext& context, const PanelInfo& panel);

/// Panels that the page lists as "No signal" or "Not producing". Needs the lock too.
int count_problems(const ApiContext& context);

/// What a panel makes at full color.
void write_panel_scale(Json& json, const ApiContext& context);

}
