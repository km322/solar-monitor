#include "solar/energy.hpp"

#include <algorithm>
#include <cstdlib>

#include "solar/number.hpp"

namespace solar {
namespace {

bool believable(Micro change, uint32_t seconds, Micro max_kw) {
    return std::abs(change) * kHourSeconds <= max_kw * seconds + kJitter * kHourSeconds;
}

std::optional<Micro> rise(uint32_t from, Micro before, uint32_t to, Micro value, Micro max_kw) {
    if (to <= from || value - before < -kJitter) return std::nullopt;
    const Micro energy = std::max<Micro>(value - before, 0);
    if (!believable(energy, to - from, max_kw)) return std::nullopt;
    return energy;
}

bool is_drop(Micro before, Micro value) { return before > kOne && value * 10 < before; }

bool is_bad_first(Micro first, Micro second) { return is_drop(second, first); }

bool is_back(Micro before, Micro value) { return value * 10 >= before * 9; }

uint32_t last_hour(uint32_t to) { return (to - 1) / kHourSeconds * kHourSeconds; }

}

void SiteSums::begin(uint32_t closed_until) {
    closed_until_ = closed_until;
    source_ = Source::kLivedata;
    solar_ = home_ = Counter{};
    grid_time_ = derived_until_ = 0;
    for (Day& day : days_) day.start = day.end = 0;
}

void SiteSums::count(const SiteSample* readings, int size, int index) {
    const SiteSample& now = readings[index];
    if (now.source != source_) {
        source_ = now.source;
        solar_ = home_ = Counter{};
        grid_time_ = derived_until_ = 0;
    }
    const auto solar = advance(solar_, &SiteSample::solar, kHourSolar, readings, size, index);
    const auto home = advance(home_, &SiteSample::home, kHourHome, readings, size, index);
    if (solar && solar->to == now.time) share(kHourSolar, &HourRecord::solar, *solar, before_last_hour(*solar));
    if (home && home->to == now.time) share(kHourHome, &HourRecord::home, *home, before_last_hour(*home));
    const bool same = solar && home && solar->from == home->from && solar->to == home->to;
    if (same && solar->to == now.time) {
        share(kHourGrid, &HourRecord::grid, {solar->from, solar->to, home->energy - solar->energy},
              before_last_hour(*home) - before_last_hour(*solar));
        derived_until_ = now.time;
    }
    if (!(now.has & kHourGrid)) return;
    if (grid_time_) {
        meter({grid_time_, now.time, now.grid - grid_value_});
    } else {
        metered_from_ = now.time;
    }
    const bool alone = !(now.has & kHourSolar) || !(now.has & kHourHome);
    const bool inside = solar && home && solar->from <= grid_time_ && home->from <= grid_time_;
    if (grid_time_ && !same && derived_until_ <= grid_time_ && (alone || grid_alone_ || inside)) {
        const Interval change{grid_time_, now.time, now.grid - grid_value_};
        if (believable(change.energy, change.to - change.from, kSiteMaxKw)) {
            share(kHourGrid, &HourRecord::grid, change, before_last_hour(change));
        }
    }
    grid_time_ = now.time;
    grid_value_ = now.grid;
    grid_alone_ = alone;
}

const HourRecord* SiteSums::hours(uint32_t day_start) const {
    for (const Day& day : days_) {
        if (day.end && day.start == day_start) return day.hours;
    }
    return nullptr;
}

std::optional<SiteSums::Interval> SiteSums::advance(Counter& counter, Micro SiteSample::* value, uint8_t flag,
                                                    const SiteSample* readings, int size, int index) {
    const SiteSample& now = readings[index];
    if (!(now.has & flag)) return std::nullopt;
    if (counter.time && now.time >= counter.bad_until && is_drop(counter.value, now.*value)) {
        for (int i = index + 1; i < size && readings[i].source == source_; ++i) {
            const SiteSample& later = readings[i];
            if (!(later.has & flag) || is_drop(counter.value, later.*value)) continue;
            if (is_back(counter.value, later.*value)) {
                counter.bad_until = later.time;
                counter.bad_counts =
                    rise(counter.time, counter.value, later.time, later.*value, kSiteMaxKw).has_value();
            }
            break;
        }
    }
    if (now.time < counter.bad_until) {
        if (!counter.bad_counts) return std::nullopt;
        return Interval{counter.time, counter.bad_until, 0};
    }
    const uint32_t from = counter.time;
    const bool has_baseline = from && !(counter.first && is_bad_first(counter.value, now.*value));
    const auto energy = rise(from, counter.value, now.time, now.*value, kSiteMaxKw);
    counter.value = now.*value;
    counter.time = now.time;
    counter.first = !from;
    if (!has_baseline || !energy) return std::nullopt;
    return Interval{from, now.time, *energy};
}

Micro SiteSums::before_last_hour(const Interval& interval) {
    const uint32_t edge = last_hour(interval.to);
    const uint32_t seconds = interval.to - interval.from;
    if (seconds > kGapSeconds || interval.from >= edge) return 0;
    return divide_rounded(interval.energy * (edge - interval.from), seconds);
}

void SiteSums::share(uint8_t flag, Micro HourRecord::* sum, const Interval& interval, Micro before) {
    const bool gap = interval.to - interval.from > kGapSeconds;
    const uint32_t edge = last_hour(interval.to);
    const auto add = [&](uint32_t from, uint32_t to, Micro energy) {
        HourRecord* hour = hour_at(from);
        if (!hour) return;
        hour->*sum += energy;
        hour->flags |= flag;
        if (gap && std::abs(energy) >= kEstimateMin) hour->flags |= kHourEstimated;
        if (!gap && flag == kHourSolar) hour->covered = static_cast<uint16_t>(hour->covered + to - from);
        if (hour->covered == kHourSeconds) hour->flags |= kHourFull;
    };
    if (!gap && interval.from < edge) add(interval.from, edge, before);
    add(std::max(interval.from, edge), interval.to, interval.energy - before);
}

void SiteSums::meter(const Interval& change) {
    if (change.to - change.from > kGapSeconds || !believable(change.energy, change.to - change.from, kSiteMaxKw)) {
        metered_from_ = change.to;
        return;
    }
    share(0, &HourRecord::metered, change, before_last_hour(change));
    const uint32_t end = change.to / kHourSeconds * kHourSeconds;
    if (end <= change.from || metered_from_ > end - kHourSeconds) return;
    if (HourRecord* const hour = hour_at(end - kHourSeconds)) hour->flags |= kHourMetered;
}

HourRecord* SiteSums::hour_at(uint32_t time) {
    if (time < closed_until_) return nullptr;
    for (Day& day : days_) {
        if (time >= day.start && time < day.end) return &day.hours[(time - day.start) / kHourSeconds];
    }
    Day& oldest = days_[days_[0].start < days_[1].start ? 0 : 1];
    oldest.start = static_cast<uint32_t>(zone_->day_start(time));
    oldest.end = static_cast<uint32_t>(zone_->next_midnight(time));
    std::fill(std::begin(oldest.hours), std::end(oldest.hours), HourRecord{});
    return &oldest.hours[(time - oldest.start) / kHourSeconds];
}

std::optional<Micro> PanelCounter::count(const PanelSample& sample, uint32_t day_start, PanelDayRecord* today) {
    if (time_ && time_ + kPanelLookback < day_start) time_ = drop_time_ = 0;
    if (drop_time_ && drop_time_ + kPanelLookback < day_start) drop_time_ = 0;
    if (today) {
        today->reported = true;
        today->known |= time_ && has_interval_;
    }
    if (!sample.lifetime_kwh) return std::nullopt;
    std::optional<Micro> energy;
    if (time_ && !(first_ && is_bad_first(value_, *sample.lifetime_kwh))) {
        follow_drop(sample, day_start, today);
        energy = count_energy(sample, day_start, today);
    }
    first_ = !time_;
    value_ = *sample.lifetime_kwh;
    time_ = sample.measured;
    return energy;
}

bool PanelCounter::recovers_with(const PanelSample& sample) const {
    return drop_time_ && sample.lifetime_kwh && is_back(drop_value_, *sample.lifetime_kwh);
}

void PanelCounter::follow_drop(const PanelSample& sample, uint32_t day_start, PanelDayRecord* today) {
    if (recovers_with(sample)) {
        value_ = drop_value_;
        time_ = drop_time_;
        drop_time_ = 0;
        if (today && drop_day_ == day_start) {
            today->energy = before_drop_.energy;
            today->steady = before_drop_.steady;
            today->estimated = before_drop_.estimated;
        }
        return;
    }
    if (!is_drop(drop_value_, *sample.lifetime_kwh) || drop_from_ + kFinalSeconds < sample.measured) drop_time_ = 0;
    if (drop_time_ || !is_drop(value_, *sample.lifetime_kwh)) return;
    drop_value_ = value_;
    drop_time_ = time_;
    drop_from_ = sample.measured;
    drop_day_ = day_start;
    before_drop_ = today ? *today : PanelDayRecord{};
}

std::optional<Micro> PanelCounter::count_energy(const PanelSample& sample, uint32_t day_start,
                                                PanelDayRecord* today) {
    const uint32_t seconds = sample.measured - time_;
    const auto energy = rise(time_, value_, sample.measured, *sample.lifetime_kwh, kPanelMaxKw);
    if (!energy) return std::nullopt;
    has_interval_ = true;
    if (!today) return energy;
    const bool gap = seconds > kGapSeconds;
    const bool whole = gap || time_ >= day_start;
    today->known = true;
    today->energy +=
        static_cast<int32_t>(whole ? *energy : divide_rounded(*energy * (sample.measured - day_start), seconds));
    if (gap) {
        today->estimated |= *energy >= kEstimateMin;
    } else {
        today->steady += static_cast<int32_t>(*energy);
    }
    return energy;
}

void EnergyEngine::begin(uint32_t closed_until) {
    closed_until_ = closed_until;
    waiting_ = 0;
    final_.begin(closed_until);
    for (OpenDay& day : open_) day.start = 0;
    source_ = Source::kLivedata;
    last_site_ = producing_ = producing_from_ = 0;
    std::fill(std::begin(panels_), std::end(panels_), PanelTrack{});
}

void EnergyEngine::add(const ReadingRecord& reading, DaySink& days, DayRecord& scratch) {
    if (reading.site) add_to_window(reading.polled, *reading.site);
    settle(reading.polled);
    if (reading.site) count_site(reading.polled, *reading.site, days, scratch);

    const PanelSample* oldest_first[kMaxPanels];
    for (int i = 0; i < reading.panel_count; ++i) oldest_first[i] = &reading.panels[i];
    std::sort(oldest_first, oldest_first + reading.panel_count,
              [](const PanelSample* a, const PanelSample* b) { return a->measured < b->measured; });
    uint32_t start = 0;
    uint32_t end = 0;
    OpenDay* day = nullptr;
    for (int i = 0; i < reading.panel_count; ++i) {
        const PanelSample& sample = *oldest_first[i];
        if (sample.measured >= end) {
            start = static_cast<uint32_t>(zone_->day_start(sample.measured));
            end = static_cast<uint32_t>(zone_->next_midnight(sample.measured));
            day = day_at(sample.measured, reading.polled, days, scratch);
        }
        count_panel(sample, start, day);
    }
    const int older = older_day();
    for (int i : {older, 1 - older}) {
        if (open_[i].start && reading.polled >= open_[i].end + kCloseSeconds) close(open_[i], days, scratch);
    }
}

void EnergyEngine::add_to_window(uint32_t polled, const SiteReading& site) {
    SiteSample& sample = window_[waiting_++];
    sample = {site.solar_kwh.value_or(0),
              site.home_kwh.value_or(0),
              site.grid_kwh.value_or(0),
              polled,
              site.source,
              0};
    if (site.solar_kwh) sample.has |= kHourSolar;
    if (site.home_kwh) sample.has |= kHourHome;
    if (site.grid_kwh) sample.has |= kHourGrid;
}

void EnergyEngine::settle(uint32_t polled) {
    int done = 0;
    while (done < waiting_ && (window_[done].time + kFinalSeconds < polled || waiting_ - done == kWindow)) {
        final_.count(window_, waiting_, done++);
    }
    std::copy(window_ + done, window_ + waiting_, window_);
    waiting_ -= done;
}

void EnergyEngine::count_site(uint32_t polled, const SiteReading& site, DaySink& days, DayRecord& scratch) {
    day_at(polled - 1, polled, days, scratch);
    if (OpenDay* today = day_at(polled, polled, days, scratch)) ++today->readings;
    if (last_site_ && site.source != source_) {
        for (OpenDay& day : open_) {
            if (!day.start) continue;
            const uint32_t first = std::max(day.start, last_site_ / kHourSeconds * kHourSeconds);
            for (uint32_t hour = first; hour < std::min(day.end, polled); hour += kHourSeconds) {
                day.switched |= 1u << (hour - day.start) / kHourSeconds;
            }
        }
    }
    if (site.solar_kw && *site.solar_kw > kProducingKw) {
        if (last_site_) producing_ += std::min<uint32_t>(polled - last_site_, kGapSeconds);
        if (producing_from_ < zone_->day_start(polled)) producing_from_ = polled;
    } else if (site.solar_kw) {
        producing_from_ = 0;
    }
    last_site_ = polled;
    source_ = site.source;
}

void EnergyEngine::count_panel(const PanelSample& sample, uint32_t day_start, OpenDay* day) {
    PanelTrack& track = panels_[sample.id];
    if (day) {
        const int32_t power = std::max<int32_t>(sample.power_kw.value_or(0), 0);
        day->top_power = std::max(day->top_power, static_cast<uint32_t>(power));
    }
    const auto energy = track.counter.count(sample, day_start, day ? &day->panels[sample.id] : nullptr);
    if (!energy) return;
    track.interval_mark = producing_;
    track.pending += static_cast<int32_t>(*energy);
    if (track.pending > kEstimateMin) {
        track.energy_mark = producing_;
        track.has_mark = true;
        track.pending = 0;
    }
}

EnergyEngine::OpenDay* EnergyEngine::day_at(uint32_t time, uint32_t polled, DaySink& days, DayRecord& scratch) {
    if (time < closed_until_) return nullptr;
    for (OpenDay& day : open_) {
        if (day.start && time >= day.start && time < day.end) return &day;
    }
    OpenDay& oldest = open_[older_day()];
    if (oldest.start) {
        if (time < oldest.start || polled < oldest.end + kCloseSeconds) return nullptr;
        close(oldest, days, scratch);
    }
    oldest = OpenDay{};
    oldest.start = static_cast<uint32_t>(zone_->day_start(time));
    oldest.end = static_cast<uint32_t>(zone_->next_midnight(time));
    return &oldest;
}

void EnergyEngine::close(OpenDay& day, DaySink& days, DayRecord& scratch) {
    fill(day, final_, scratch);
    closed_until_ = day.end;
    final_.close_until(day.end);
    day.start = 0;
    days.on_day_over(scratch);
}

void EnergyEngine::update() {
    now_ = final_;
    for (int i = 0; i < waiting_; ++i) now_.count(window_, waiting_, i);
}

void EnergyEngine::forget_panel(uint8_t panel) {
    panels_[panel] = PanelTrack{};
    for (OpenDay& day : open_) day.panels[panel] = PanelDayRecord{};
}

void EnergyEngine::fill(const OpenDay& open, const SiteSums& sums, DayRecord& day) {
    DayTotals totals;
    totals.start = open.start;
    totals.hours = static_cast<uint8_t>((open.end - open.start) / kHourSeconds);
    totals.top_power = open.top_power;
    totals.readings = open.readings;
    const HourRecord* hours = sums.hours(open.start);
    for (int i = 0; i < 25; ++i) {
        HourRecord& hour = day.hours[i];
        hour = hours ? hours[i] : HourRecord{};
        if (open.switched >> i & 1) hour.flags |= kHourEstimated;
        totals.solar += hour.solar;
        totals.home += hour.home;
        totals.grid += hour.grid;
        totals.full_hours += (hour.flags & kHourFull) != 0;
        if (hour.flags & kHourSolar) totals.flags |= DayTotals::kSolar;
        if (hour.flags & kHourHome) totals.flags |= DayTotals::kHome;
        if (hour.flags & kHourGrid) totals.flags |= DayTotals::kGrid;
        if (hour.flags & kHourEstimated) {
            totals.flags |= DayTotals::kEstimated;
        } else if (hour.flags & (kHourSolar | kHourHome)) {
            totals.flags |= DayTotals::kTopHour;
            totals.top_hour = std::max(totals.top_hour, static_cast<uint32_t>(std::max(hour.solar, hour.home)));
        }
    }
    std::copy(std::begin(open.panels), std::end(open.panels), day.panels);
    for (const PanelDayRecord& panel : open.panels) {
        totals.top_panel = std::max(totals.top_panel, static_cast<uint32_t>(panel.steady));
    }
    day.totals = totals;
}

bool EnergyEngine::open_day(int index, DayRecord& day) const {
    const OpenDay& open = open_[index == 0 ? 1 - older_day() : older_day()];
    if (!open.start) return false;
    fill(open, now_, day);
    return true;
}

std::optional<uint32_t> EnergyEngine::producing_since(Time now) const {
    if (!producing_from_ || producing_from_ < zone_->day_start(now)) return std::nullopt;
    return producing_from_;
}

bool EnergyEngine::made_energy(uint8_t panel) const {
    const PanelTrack& track = panels_[panel];
    if (producing_ < kRedSeconds || !track.counter.has_interval()) return true;
    const uint32_t window_start = producing_ - kRedSeconds;
    return track.interval_mark <= window_start || (track.has_mark && track.energy_mark > window_start);
}

}
