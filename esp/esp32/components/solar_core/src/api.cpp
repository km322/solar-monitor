#include "solar/api.hpp"

#include <algorithm>
#include <cstdio>

#include "solar/energy.hpp"
#include "solar/http.hpp"
#include "solar/number.hpp"
#include "solar/panels.hpp"
#include "solar/pge_view.hpp"

namespace solar {
namespace {

constexpr int kPowerCycleHintSeconds = kDaySeconds;
constexpr Date kEarliestDate{2000, 1, 1};
constexpr int kScaleHistoryDays = 730;
constexpr int kPanelScaleDays = 30;
constexpr Micro kPanelRatedKw = 320'000;
constexpr int kSunnyDayHours = 6;
constexpr int kDetailDays = 7;
constexpr int kPanelLookbackDays = kPanelLookback / kDaySeconds;
constexpr const char* kRangeNames[] = {"day", "week", "month", "year", "lifetime"};

using Title = Text<48>;

bool is_producing(std::optional<Micro> solar_kw) { return solar_kw && *solar_kw > kProducingKw; }
bool reads_below_zero(std::optional<Micro> home_kw) { return home_kw && *home_kw < kNegativeHomeKw; }

const char* status_sentence(bool producing, std::optional<Micro> grid, std::optional<Micro> home) {
    if (reads_below_zero(home)) {
        return producing ? "Your panels are producing power. "
                           "The home and grid readings look wrong right now (see the warning below)."
                         : "Your panels are resting. "
                           "The home and grid readings look wrong right now (see the warning below).";
    }
    if (producing) {
        if (!grid) return "Your panels are producing power.";
        if (*grid < -kFlowKw) return "Solar is powering your home and exporting to the grid.";
        if (*grid > kFlowKw) return "Solar is powering part of your home. The rest is coming from the grid.";
        return "Solar is powering your home.";
    }
    if (!grid) return "Your panels are resting. They will start again when the sun is up.";
    return "Your panels are resting. Your home is using power from the grid.";
}

void write_power_now(Json& json, std::optional<Micro> solar, std::optional<Micro> grid, std::optional<Micro> home) {
    const bool producing = is_producing(solar);
    json.key("state").string(producing ? "producing" : "resting");
    json.key("message").string(status_sentence(producing, grid, home));
    json.key("solar_kw").micro(solar ? std::max<Micro>(*solar, 0) : solar);
    json.key("home_kw").micro(home);
    json.key("grid_kw").micro(grid ? std::max(*grid, -*grid) : grid);
    json.key("grid_direction");
    if (!grid) {
        json.null();
    } else {
        json.string(*grid > kFlowKw ? "importing" : *grid < -kFlowKw ? "exporting" : "idle");
    }
}

void write_no_power(Json& json, const char* state, const char* message) {
    json.key("state").string(state);
    json.key("message");
    message ? json.string(message) : json.null();
    for (const char* name : {"solar_kw", "home_kw", "grid_kw", "grid_direction"}) json.key(name).null();
}

void write_card(Json& json, const ApiContext& context) {
    if (context.card) json.key("card").string(to_text(context.card->state));
}

void write_home_alert(Json& json, const ApiContext& context, bool now) {
    const auto below = context.history.home_below_zero(context.now - kBelowZeroDays * kDaySeconds);
    if (!below) {
        json.null();
        return;
    }
    json.begin_object();
    json.key("now").boolean(now);
    json.key("count").integer(below->count);
    json.key("days").integer(kBelowZeroDays);
    json.end_object();
}

class Totals {
   public:
    void add(const Energy& energy) {
        add(solar_, energy.solar);
        add(home_, energy.home);
        add(grid_, energy.grid);
    }

    void write(Json& json) const {
        json.begin_object();
        json.key("production").micro(solar_);
        json.key("consumption").micro(home_);
        json.key("net").micro(grid_);
        json.key("energy_mix");
        solar_ && home_.value_or(0) > 0 ? json.integer(percent(*solar_, *home_)) : json.null();
        json.end_object();
    }

   private:
    static void add(std::optional<Micro>& sum, std::optional<Micro> part) {
        if (part) sum = sum.value_or(0) + *part;
    }

    std::optional<Micro> solar_, home_, grid_;
};

struct Span {
    Date first, end;
};

Span span_of(Range range, Date anchor, Date first_day) {
    const Date month = add_months(anchor, 0);
    const Date january{anchor.year, 1, 1};
    switch (range) {
        case Range::kDay: return {anchor, add_days(anchor, 1)};
        case Range::kWeek: {
            const Date sunday = add_days(anchor, -weekday(anchor));
            return {sunday, add_days(sunday, 7)};
        }
        case Range::kMonth: return {month, add_months(month, 1)};
        case Range::kYear: return {january, add_months(january, 12)};
        case Range::kLifetime: break;
    }
    return {{std::min(first_day.year, anchor.year), 1, 1}, add_months(january, 12)};
}

Date shift_anchor(Range range, Date anchor, int steps) {
    switch (range) {
        case Range::kDay: return add_days(anchor, steps);
        case Range::kWeek: return add_days(anchor, 7 * steps);
        case Range::kMonth: return add_months(anchor, steps);
        default: return add_months({anchor.year, 1, 1}, 12 * steps);
    }
}

Date next_bucket(Range range, Date date) {
    switch (range) {
        case Range::kMonth: return std::min(add_days(date, 7 - weekday(date)), add_months(date, 1));
        case Range::kYear: return add_months(date, 1);
        case Range::kLifetime: return add_months(date, 12);
        default: return add_days(date, 1);
    }
}

Title range_title(Range range, Date anchor, const Span& span) {
    char text[48];
    switch (range) {
        case Range::kDay: return long_date(anchor);
        case Range::kWeek: {
            const Date last = add_days(span.end, -1);
            std::snprintf(text, sizeof text, "%.3s %d - %.3s %d, %d", month_name(span.first.month).data(),
                          span.first.day, month_name(last.month).data(), last.day, last.year);
            break;
        }
        case Range::kMonth: {
            const std::string_view month = month_name(anchor.month);
            std::snprintf(text, sizeof text, "%.*s %d", static_cast<int>(month.size()), month.data(), anchor.year);
            break;
        }
        case Range::kYear: std::snprintf(text, sizeof text, "%d", anchor.year); break;
        case Range::kLifetime: return Title("Since the logger started");
    }
    return Title(text);
}

Text<8> bucket_label(Range range, Date first, Date last) {
    if (range == Range::kWeek) return Text<8>(weekday_name(weekday(first)).substr(0, 3));
    if (range == Range::kYear) return Text<8>(month_name(first.month).substr(0, 3));
    char text[8];
    if (range == Range::kLifetime) {
        std::snprintf(text, sizeof text, "%d", first.year);
    } else if (first == last) {
        std::snprintf(text, sizeof text, "%d", first.day);
    } else {
        std::snprintf(text, sizeof text, "%d-%d", first.day, last.day);
    }
    return Text<8>(text);
}

Text<8> hour_label(int hour) {
    char text[8];
    std::snprintf(text, sizeof text, "%d %s", hour % 12 ? hour % 12 : 12, hour < 12 ? "AM" : "PM");
    return Text<8>(text);
}

void write_bucket(Json& json, const HistoryReader& history, Time start, Time end, const Text<8>& label,
                  Totals& totals) {
    const Energy energy = history.energy(start, end);
    totals.add(energy);
    json.begin_object();
    json.key("label").string(label.view());
    json.key("start").integer(start);
    json.key("end").integer(end);
    json.key("production").micro(energy.solar);
    json.key("consumption").micro(energy.home);
    json.key("net").micro(energy.grid);
    json.key("estimated").boolean(energy.estimated);
    json.key("has_data").boolean(energy.has_data());
    json.key("complete").boolean(energy.complete);
    json.key("filled").null();
    json.end_object();
}

int full_sun_hours(Range range) {
    switch (range) {
        case Range::kDay: return 1;
        case Range::kWeek: return kSunnyDayHours;
        case Range::kMonth: return kSunnyDayHours * 7;
        case Range::kYear: return kSunnyDayHours * 31;
        case Range::kLifetime: break;
    }
    return 1700;
}

std::optional<Micro> best_bucket(const ApiContext& context, Range range, Date from, Date today) {
    const TimeZone& zone = context.zone;
    Date date = span_of(range, from, from).first;
    Time start = zone.midnight(date);
    if (range == Range::kDay || range == Range::kWeek) {
        const Peaks peaks = context.history.peaks(start, zone.midnight(add_days(today, 1)));
        return range == Range::kDay ? peaks.hour : peaks.day;
    }
    std::optional<Micro> best;
    while (!(today < date)) {
        date = next_bucket(range, date);
        const Time end = zone.midnight(date);
        const Energy energy = context.history.energy(start, end);
        best = std::max({best, energy.solar, energy.home});
        start = end;
    }
    return best;
}

std::optional<Micro> chart_scale(const ApiContext& context, Range range, Date first_day, Date today) {
    const Date from = std::max(first_day, add_days(today, -kScaleHistoryDays));
    const std::optional<Micro> best = best_bucket(context, range, from, today);
    if (!best) return best;
    return std::max(*best, PanelNumbers(context.history).count() * kPanelRatedKw * full_sun_hours(range));
}

struct PanelScale {
    std::optional<Micro> power_kw, day_kwh;
};

PanelScale panel_scale(const ApiContext& context) {
    const Time since = context.now - kPanelScaleDays * kDaySeconds;
    const int count = context.history.panel_count();
    for (int i = 0; i < count; ++i) {
        if (context.history.panel(i).last.measured < since) continue;
        const PanelPeaks peaks = context.history.panel_peaks(since);
        return {std::max<Micro>(peaks.power_kw, kPanelRatedKw),
                std::max(peaks.day_kwh, kPanelRatedKw * kSunnyDayHours)};
    }
    return {};
}

void write_panels_end(Json& json, const ApiContext& context, std::optional<Time> updated,
                      std::optional<Time> site_updated) {
    json.key("updated").integer(updated);
    json.key("last_site_update").integer(site_updated);
    json.key("scale");
    write_panel_scale(json, context);
    json.end_object();
}

bool median_above(int32_t* values, int count, Micro threshold) {
    std::sort(values, values + count);
    return count > 0 && Micro{values[(count - 1) / 2]} + values[count / 2] > 2 * threshold;
}

Fleet read_fleet(const ApiContext& context, const PanelNumbers& numbers, const std::optional<StoredReading>& site,
                 Time today) {
    const HistoryReader& history = context.history;
    const int known = history.panel_count();
    Fleet fleet;
    fleet.now = context.now;
    fleet.site_fresh = site && context.now - site->polled <= kStaleSiteSeconds;
    for (int i = 0; i < known; ++i) {
        if (numbers.number(i)) fleet.newest = std::max<Time>(fleet.newest, history.panel(i).last.measured);
    }
    int32_t values[kMaxPanels];
    int count = 0;
    for (int i = 0; i < known; ++i) {
        const PanelInfo panel = history.panel(i);
        if (numbers.number(i) && fleet.is_fresh(panel)) values[count++] = panel.last.power_kw.value_or(0);
    }
    fleet.producing = fleet.site_fresh && is_producing(site->site.solar_kw) && count * 2 >= numbers.count();
    fleet.peers_producing = median_above(values, count, kPeerProducingKw);
    count = 0;
    for (int i = 0; i < known; ++i) {
        if (!numbers.number(i)) continue;
        const PanelDay day = history.panel_day(history.panel(i).id, today);
        if (day.kwh) values[count++] = static_cast<int32_t>(*day.kwh);
    }
    fleet.peers_made_energy = median_above(values, count, kPeerTodayKwh);
    if (fleet.producing) fleet.producing_since = history.producing_since(context.now);
    return fleet;
}

/// The panel's readings from `start` on. The highest power; nothing if there are none.
std::optional<Micro> write_power_curve(Json& json, const HistoryReader& history, uint8_t panel, Time start) {
    std::optional<Micro> peak;
    history.visit_readings(start, ReadingVisit([&](const ReadingRecord& reading) {
        for (int i = 0; i < reading.panel_count; ++i) {
            const PanelSample& sample = reading.panels[i];
            if (sample.id != panel || sample.measured < start) continue;
            const Micro power = sample.power_kw.value_or(0);
            json.begin_object();
            json.key("t").integer(sample.measured);
            json.key("w").watts(power);
            json.end_object();
            peak = std::max(peak, std::optional(power));
        }
        return true;
    }));
    return peak;
}

class PanelDays {
   public:
    PanelDays(const ApiContext& context, uint8_t id)
        : context_(context), id_(id), today_(context.zone.date(context.now)) {}

    Date date(int days_ago) const { return add_days(today_, -days_ago); }
    PanelDay day(int days_ago) const { return context_.history.panel_day(id_, midnight(days_ago)); }

    /// The full days since `first_seen`, without those the board was off and nothing was recovered later.
    std::optional<Micro> average(Time first_seen) const {
        const Date first_day = context_.zone.date(first_seen);
        Micro sum = 0;
        int count = 0;
        for (int ago = 1; ago <= kDetailDays && first_day < date(ago); ++ago) {
            const std::optional<Micro> kwh = day(ago).kwh;
            if (!kwh && !context_.history.site_read_on(midnight(ago)) && !recovered_later(ago)) continue;
            sum += kwh.value_or(0);
            ++count;
        }
        return count ? std::optional(divide_rounded(sum, count)) : std::nullopt;
    }

   private:
    Time midnight(int days_ago) const { return context_.zone.midnight(date(days_ago)); }

    bool recovered_later(int days_ago) const {
        int later = days_ago - 1;
        while (later > 0 && !day(later).kwh) --later;
        if (later == 0) return false;
        for (int ago = later + 1; ago <= later + kPanelLookbackDays; ++ago) {
            if (day(ago).reported) return true;
        }
        return false;
    }

    const ApiContext& context_;
    uint8_t id_;
    Date today_;
};

}

const char* parse_date(std::string_view query, Date today, Date& date) {
    Text<16> text;
    const Field field = read_field(query, "date", text);
    const std::optional<Date> asked = text.empty() ? today : parse_iso_date(text.view());
    if (field == Field::kBad || !asked) return "date must be YYYY-MM-DD";
    if (*asked < kEarliestDate) return "date must be on or after 2000-01-01";
    date = std::min(*asked, today);
    return nullptr;
}

const char* parse_history_query(std::string_view query, Date today, HistoryQuery& parsed) {
    parsed.range = Range::kDay;
    if (const char* error = parse_date(query, today, parsed.anchor)) return error;
    Text<16> name;
    const Field range = read_field(query, "range", name);
    if (range == Field::kBad || !name.empty()) {
        const auto* found = std::find(std::begin(kRangeNames), std::end(kRangeNames), name.view());
        if (found == std::end(kRangeNames)) return "range must be one of day, week, month, year, lifetime";
        parsed.range = static_cast<Range>(found - kRangeNames);
    }
    return nullptr;
}

void write_now(Json& json, const ApiContext& context) {
    const std::optional<StoredReading> latest = context.history.latest();
    json.begin_object();
    json.key("site_name").string(context.site_name);
    json.key("now").integer(context.now);
    json.key("has_consumption").boolean(context.history.has_grid());
    json.key("last_update").integer(latest ? std::optional(latest->polled) : std::nullopt);
    json.key("reading_ts");
    if (!latest) {
        json.null();
        write_no_power(json, context.polls.last && !context.polls.ok ? "offline" : "waiting", nullptr);
        for (const char* name : {"today", "lifetime_production", "home_alert"}) json.key(name).null();
        json.key("pge_check");
        write_pge_check(json, context);
        write_card(json, context);
        json.end_object();
        return;
    }
    const SiteReading& site = latest->site;
    json.integer(site.pvs_time.value_or(latest->polled));
    const Time age = context.now - latest->polled;
    const bool current = age <= kStaleSiteSeconds;
    if (current) {
        write_power_now(json, site.solar_kw, site.grid_kw, site.home_kw);
    } else {
        write_no_power(json, "offline",
                       age > kPowerCycleHintSeconds
                           ? "This often helps: switch the solar monitoring box's breaker off for 30 seconds, then "
                             "back on."
                           : nullptr);
    }
    Totals today;
    today.add(context.history.energy(context.zone.day_start(context.now), context.zone.next_midnight(context.now)));
    json.key("today");
    today.write(json);
    json.key("lifetime_production").micro(site.solar_kwh);
    json.key("home_alert");
    write_home_alert(json, context, current && reads_below_zero(site.home_kw));
    json.key("pge_check");
    write_pge_check(json, context);
    write_card(json, context);
    json.end_object();
}

void write_live(Json& json, const std::optional<LiveReading>& reading) {
    json.begin_object();
    json.key("ok").boolean(reading.has_value());
    if (reading) {
        json.key("ts").integer(reading->time);
        write_power_now(json, reading->solar_kw, reading->grid_kw, reading->home_kw);
        json.key("home_below_zero").boolean(reads_below_zero(reading->home_kw));
    }
    json.end_object();
}

void write_history(Json& json, const ApiContext& context, const HistoryQuery& query) {
    const TimeZone& zone = context.zone;
    const Date today = zone.date(context.now);
    const std::optional<Time> first = context.history.first_day();
    const Date first_day = first ? zone.date(*first) : today;
    const Range range = query.range;
    const Span span = span_of(range, query.anchor, first ? first_day : query.anchor);

    json.begin_object();
    json.key("range").string(kRangeNames[static_cast<int>(range)]);
    json.key("anchor").string(to_iso(query.anchor).view());
    json.key("title").string(range_title(range, query.anchor, span).view());
    const Date previous = shift_anchor(range, query.anchor, -1);
    const Date following = shift_anchor(range, query.anchor, 1);
    const bool has_previous = range != Range::kLifetime && first && first_day < span.first;
    const bool has_following = range != Range::kLifetime && !(today < span.end);
    json.key("prev");
    has_previous ? json.string(to_iso(previous).view()) : json.null();
    json.key("next");
    has_following ? json.string(to_iso(following).view()) : json.null();
    json.key("has_consumption").boolean(context.history.has_grid());
    json.key("scale").begin_object();
    json.key("max_kwh").micro(first ? chart_scale(context, range, first_day, today) : std::nullopt);
    json.end_object();

    Totals totals;
    json.key("buckets").begin_array();
    Time start = zone.midnight(span.first);
    if (range == Range::kDay) {
        for (const Time end = zone.midnight(span.end); start < end; start += kHourSeconds) {
            write_bucket(json, context.history, start, start + kHourSeconds, hour_label(zone.local(start).hour),
                         totals);
        }
    } else {
        for (Date date = span.first; date < span.end;) {
            const Date next = next_bucket(range, date);
            const Text<8> label = bucket_label(range, date, add_days(next, -1));
            date = next;
            const Time end = zone.midnight(date);
            write_bucket(json, context.history, start, end, label, totals);
            start = end;
        }
    }
    json.end_array();
    json.key("totals");
    totals.write(json);
    json.end_object();
}

void write_panels(Json& json, const ApiContext& context) {
    const HistoryReader& history = context.history;
    const std::optional<StoredReading> site = history.latest();
    const std::optional<Time> site_updated = site ? std::optional(site->polled) : std::nullopt;
    json.begin_object();
    json.key("state");
    if (history.panel_count() == 0) {
        json.string("waiting");
        json.key("panels").begin_array().end_array();
        json.key("total_power_w").null();
        json.key("today_kwh").null();
        write_panels_end(json, context, std::nullopt, site_updated);
        return;
    }
    const PanelNumbers numbers(history, context.roof);
    const Time today = context.zone.day_start(context.now);
    const Fleet fleet = read_fleet(context, numbers, site, today);
    json.string(!fleet.site_fresh ? "offline" : fleet.producing ? "producing" : "resting");
    Micro total_kw = 0;
    Micro total_kwh = 0;
    json.key("panels").begin_array();
    for (int i = 0; i < history.panel_count(); ++i) {
        if (!numbers.number(i)) continue;
        const PanelInfo panel = history.panel(i);
        const std::optional<Micro> kwh = history.panel_day(panel.id, today).kwh;
        json.begin_object();
        json.key("sn").string(panel.serial);
        json.key("number").integer(numbers.number(i));
        json.key("power_w");
        if (fleet.producing && fleet.is_fresh(panel)) {
            const Micro power = panel.last.power_kw.value_or(0);
            json.watts(power);
            total_kw += power;
        } else {
            json.integer(0);
        }
        json.key("today_kwh").micro(kwh);
        json.key("status").string(to_text(panel_status(panel, fleet, kwh)));
        json.end_object();
        total_kwh += kwh.value_or(0);
    }
    json.end_array();
    json.key("total_power_w").watts(fleet.site_fresh ? std::optional(total_kw) : std::nullopt);
    json.key("today_kwh").micro(total_kwh);
    write_panels_end(json, context, fleet.newest, site_updated);
}

int count_problems(const ApiContext& context) {
    const HistoryReader& history = context.history;
    const PanelNumbers numbers(history);
    const Time today = context.zone.day_start(context.now);
    const Fleet fleet = read_fleet(context, numbers, history.latest(), today);
    int count = 0;
    for (int i = 0; i < history.panel_count(); ++i) {
        if (!numbers.number(i)) continue;
        const PanelInfo panel = history.panel(i);
        const PanelStatus status = panel_status(panel, fleet, history.panel_day(panel.id, today).kwh);
        count += status == PanelStatus::kOrange || status == PanelStatus::kRed;
    }
    return count;
}

void write_panel(Json& json, const ApiContext& context, const PanelInfo& panel) {
    const PanelDays days(context, panel.id);
    json.begin_object();
    json.key("sn").string(panel.serial);
    json.key("model");
    panel.model.empty() ? json.null() : json.string(panel.model);
    json.key("last_report").integer(panel.last.measured);
    json.key("daily").begin_array();
    for (int ago = kDetailDays - 1; ago >= 0; --ago) {
        const PanelDay day = days.day(ago);
        const Date date = days.date(ago);
        json.begin_object();
        json.key("date").string(to_iso(date).view());
        json.key("label").string(weekday_name(weekday(date)).substr(0, 3));
        json.key("kwh").micro(day.kwh);
        json.key("estimated").boolean(day.estimated);
        json.end_object();
    }
    json.end_array();
    json.key("seven_day_average_kwh").micro(days.average(panel.first_seen));
    const PanelScale scale = panel_scale(context);
    json.key("scale").begin_object();
    json.key("power_w_max").watts(scale.power_kw);
    json.key("daily_kwh_max").micro(scale.day_kwh);
    json.end_object();
    json.key("today_curve").begin_array();
    const auto peak = write_power_curve(json, context.history, panel.id, context.zone.day_start(context.now));
    json.end_array();
    json.key("peak_w_today").watts(peak);
    json.key("details").begin_object();
    json.key("lifetime_kwh").micro(panel.last.lifetime_kwh);
    json.key("temp_c").number(panel.last.temp_c10, 1);
    json.key("dc_volts").number(panel.last.dc_volts10, 1);
    json.end_object();
    json.end_object();
}

void write_panel_scale(Json& json, const ApiContext& context) {
    const PanelScale scale = panel_scale(context);
    json.begin_object();
    json.key("power_w_max").watts(scale.power_kw);
    json.key("today_kwh_max").micro(scale.day_kwh);
    json.end_object();
}

}
