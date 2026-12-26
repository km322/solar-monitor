#pragma once

#include <optional>
#include <string_view>

#include "solar/card.hpp"
#include "solar/history.hpp"
#include "solar/json.hpp"
#include "solar/logger.hpp"
#include "solar/timezone.hpp"

namespace solar {

struct ApiContext {
    const HistoryReader& history;
    const TimeZone& zone;
    const PollStatus& polls;
    std::string_view site_name;
    Time now;
    /// Null without an SD card reader.
    const CardStatus* card = nullptr;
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

/// Adds its members to the object that is being written.
void write_below_zero(Json& json, const BelowZero& below);
/// What a panel makes at full color.
void write_panel_scale(Json& json, const ApiContext& context);

}
