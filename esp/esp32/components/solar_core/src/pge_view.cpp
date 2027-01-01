#include "solar/pge_view.hpp"

#include <algorithm>
#include <cstdlib>

#include "solar/pge_sync.hpp"

namespace solar {
namespace {

constexpr Micro kToleranceKwh = kOne / 2;
constexpr int kTolerancePercent = 10;
constexpr Micro kReversedMinKwh = kOne;
constexpr int kReportDays = 60;
constexpr int kHomeDays = 7;
constexpr int kMaxFlagged = 200;
constexpr int kMaxDayHours = 25;

enum class Match : uint8_t { kMatched, kFlagged, kNoPvs, kEstimated };
constexpr const char* kMatchNames[] = {"matched", "flagged", "no_pvs", "estimated"};

struct CheckedHour {
    Time start = 0;
    Micro pge = 0;
    Micro pvs = 0;  ///< only if it was compared
    Match match = Match::kNoPvs;
};

/// The PVS measured the grid from `first`, or from before all that matters if that is 0, until `last`.
struct Measured {
    Time first = 0;
    Time last = 0;
};

Measured measured_hours(const HistoryReader& history, Time since) {
    const std::optional<StoredReading> latest = history.latest();
    Time after = since - kMaxDayHours * kHourSeconds;
    while (const DayRecord* const day = latest ? history.next_day(after) : nullptr) {
        for (int i = 0; i < day->totals.hours; ++i) {
            const HourRecord& hour = day->hours[i];
            if (!(hour.flags & (kHourGrid | kHourMetered))) continue;
            const Time first = Time{day->totals.start} + i * kHourSeconds + (metered_grid(hour) ? 0 : 1);
            const bool after_an_outage = first > since && history.energy(0, since).grid;
            return {after_an_outage ? 0 : first, latest->polled};
        }
    }
    if (latest && latest->site.grid_kwh) return {latest->polled, latest->polled};
    return {};
}

Match compare(Micro pge, Micro pvs) {
    const Micro larger = std::max(std::abs(pge), std::abs(pvs));
    const bool matches = std::abs(pvs - pge) * 100 <= std::max(kToleranceKwh * 100, larger * kTolerancePercent);
    return matches ? Match::kMatched : Match::kFlagged;
}

/// "reversed": one says bought and the other sold, and both 1 kWh or more.
const char* mismatch_kind(Micro pge, Micro pvs) {
    const bool opposite = (pge < 0) != (pvs < 0);
    if (opposite && std::min(std::abs(pge), std::abs(pvs)) >= kReversedMinKwh) return "reversed";
    return pvs > pge ? "pvs_high" : "pvs_low";
}

/// How many hours of the summary or of one day had each outcome, and the sums of those compared.
struct Group {
    int counts[4] = {};
    Micro pge = 0;
    Micro pvs = 0;

    void add(const CheckedHour& hour) {
        ++counts[static_cast<int>(hour.match)];
        if (hour.match != Match::kMatched && hour.match != Match::kFlagged) return;
        pge += hour.pge;
        pvs += hour.pvs;
    }
    int count(Match match) const { return counts[static_cast<int>(match)]; }
    int hours() const { return counts[0] + counts[1] + counts[2] + counts[3]; }
    std::optional<Micro> if_compared(Micro kwh) const {
        return count(Match::kMatched) + count(Match::kFlagged) ? std::optional(kwh) : std::nullopt;
    }

    void write(Json& json) const {
        json.key("hours").integer(hours());
        for (int i = 0; i < 4; ++i) json.key(kMatchNames[i]).integer(counts[i]);
        json.key("pge_net").micro(if_compared(pge));
        json.key("pvs_net").micro(if_compared(pvs));
        json.key("pge_cost").null();
        json.key("app_cost").null();
    }
};

/// PG&E's hours of the last `days` days, each with what the PVS counted.
class Comparison {
   public:
    Comparison(const ApiContext& context, int days)
        : context_(context),
          since_(first_day_checked(context.history, context.zone, context.now - days * kDaySeconds)),
          measured_(measured_hours(context.history, since_)) {}

    Time since() const { return since_; }

    /// Oldest first, those that start from `from` until `to`.
    template <class Visit>
    void each_hour(Time from, Time to, Visit visit) const {
        Time start = (std::max(from, since_) + kHourSeconds - 1) / kHourSeconds * kHourSeconds;
        Time after = start - kMaxDayHours * kHourSeconds;
        const DayRecord* day = context_.history.next_day(after);
        for (; start < to && start <= context_.now; start += kHourSeconds) {
            const std::optional<Micro> net = context_.pge_hours->net(start);
            if (!net) continue;
            while (day && start >= Time{day->totals.start} + day->totals.hours * kHourSeconds) {
                day = context_.history.next_day(after);
            }
            CheckedHour hour{start, *net};
            if (start >= measured_.first && start + kHourSeconds <= measured_.last) {
                hour.match = Match::kEstimated;
                const bool has_day = day && start >= day->totals.start;
                const std::optional<Micro> pvs =
                    has_day ? metered_grid(day->hours[(start - day->totals.start) / kHourSeconds]) : std::nullopt;
                if (pvs) {
                    hour.pvs = *pvs;
                    hour.match = compare(hour.pge, hour.pvs);
                }
            }
            visit(hour);
        }
    }

    /// Newest first, the midnights of all its days and of some before.
    template <class Visit>
    void each_day(Visit visit) const {
        for (Time day = context_.zone.day_start(context_.now); day + kMaxDayHours * kHourSeconds > since_;
             day = context_.zone.day_start(day - 1)) {
            visit(day, context_.zone.next_midnight(day));
        }
    }

   private:
    const ApiContext& context_;
    const Time since_;
    const Measured measured_;
};

const char* to_text(PgeSync::State state) {
    switch (state) {
        case PgeSync::State::kIdle: return "idle";
        case PgeSync::State::kRunning: return "running";
        case PgeSync::State::kChoose: return "choose";
        case PgeSync::State::kCode: return "code";
    }
    return "";
}

std::optional<Time> if_ever(Time time) { return time ? std::optional(time) : std::nullopt; }

void write_last_error(Json& json, const PgeStatus& status) {
    json.key("last_error");
    status.last_error.empty() ? json.null() : json.string(status.last_error.view());
}

void write_status(Json& json, const PgeSync& sync) {
    const PgeSync::State state = sync.state();
    const PgeStatus& status = sync.status();
    json.begin_object();
    json.key("state").string(to_text(state));
    json.key("options").begin_array();
    for (const PgeOption option : {PgeOption::kEmail, PgeOption::kPhone}) {
        const std::string_view label = sync.option_label(option);
        if (state != PgeSync::State::kChoose || label.empty()) continue;
        json.begin_object();
        json.key("id").string(pge_option_name(option));
        json.key("label").string(label);
        json.end_object();
    }
    json.end_array();
    json.key("problem").null();
    json.key("last_sync").integer(if_ever(status.last_sync));
    json.key("last_attempt").integer(if_ever(status.last_attempt));
    write_last_error(json, status);
    json.key("last_full_sync").null();
    json.key("needs_code").boolean(status.needs_code);
    json.key("auth_failed").boolean(sync.paused());
    json.end_object();
}

void write_days(Json& json, const Comparison& comparison, const TimeZone& zone) {
    json.key("days").begin_array();
    comparison.each_day([&](Time from, Time to) {
        Group group;
        comparison.each_hour(from, to, [&](const CheckedHour& hour) { group.add(hour); });
        if (!group.hours()) return;
        json.begin_object();
        json.key("date").string(to_iso(zone.date(from)).view());
        group.write(json);
        json.key("diff").micro(group.if_compared(group.pvs - group.pge));
        json.end_object();
    });
    json.end_array();
}

void write_flagged(Json& json, const Comparison& comparison) {
    json.key("flagged").begin_array();
    int left = kMaxFlagged;
    comparison.each_day([&](Time from, Time to) {
        CheckedHour flagged[kMaxDayHours];
        int count = 0;
        if (left == 0) return;
        comparison.each_hour(from, to, [&](const CheckedHour& hour) {
            if (hour.match == Match::kFlagged) flagged[count++] = hour;
        });
        for (; count > 0 && left > 0; --left) {
            const CheckedHour& hour = flagged[--count];
            json.begin_object();
            json.key("start").integer(hour.start);
            json.key("pge_net").micro(hour.pge);
            json.key("pvs_net").micro(hour.pvs);
            json.key("diff").micro(hour.pvs - hour.pge);
            json.key("kind").string(mismatch_kind(hour.pge, hour.pvs));
            json.end_object();
        }
    });
    json.end_array();
}

}

void write_pge_report(Json& json, const ApiContext& context) {
    const Comparison comparison(context, kReportDays);
    Group total;
    Time first = 0, last = 0;
    comparison.each_hour(comparison.since(), context.now + 1, [&](const CheckedHour& hour) {
        if (!total.hours()) first = hour.start;
        last = hour.start;
        total.add(hour);
    });
    json.begin_object();
    json.key("status");
    write_status(json, *context.pge);
    json.key("has_grid_meter").boolean(context.history.has_grid());
    json.key("tolerance_kwh").micro(kToleranceKwh);
    json.key("tolerance_pct").integer(kTolerancePercent);
    json.key("summary");
    if (total.hours()) {
        json.begin_object();
        json.key("first").integer(first);
        json.key("last").integer(last);
        total.write(json);
        json.end_object();
    } else {
        json.null();
    }
    write_days(json, comparison, context.zone);
    write_flagged(json, comparison);
    json.key("flagged_total").integer(total.count(Match::kFlagged));
    json.key("older_since").null();
    json.key("can_pull_all").boolean(false);
    json.end_object();
}

void write_pge_check(Json& json, const ApiContext& context) {
    if (!context.pge) {
        json.null();
        return;
    }
    const Comparison comparison(context, kHomeDays);
    Group total;
    comparison.each_hour(comparison.since(), context.now + 1, [&](const CheckedHour& hour) { total.add(hour); });
    const PgeStatus& status = context.pge->status();
    json.begin_object();
    json.key("days").integer(kHomeDays);
    json.key("flagged").integer(total.count(Match::kFlagged));
    json.key("status").begin_object();
    json.key("last_attempt").integer(if_ever(status.last_attempt));
    write_last_error(json, status);
    json.key("needs_code").boolean(status.needs_code);
    json.key("auth_failed").boolean(context.pge->paused());
    json.end_object().end_object();
}

Time first_day_checked(const HistoryReader& history, const TimeZone& zone, Time since) {
    const Time first = measured_hours(history, since).first;
    return first ? std::max(since, zone.day_start(first)) : since;
}

}
