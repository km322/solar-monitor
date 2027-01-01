#include "solar/timelapse.hpp"

#include <algorithm>

#include "solar/panels.hpp"

namespace solar {
namespace {

void write_date(Json& json, const char* name, std::optional<Date> date) {
    json.key(name);
    date ? json.string(to_iso(*date).view()) : json.null();
}

}

Time first_whole_day(const HistoryReader& history) {
    const std::optional<Time> gone = history.readings_gone_before();
    return gone ? *gone + kPanelLookback : 0;
}

bool has_panels(const DayRecord& day) {
    return std::any_of(std::begin(day.panels), std::end(day.panels),
                       [](const PanelDayRecord& panel) { return panel.reported; });
}

Timelapse::Timelapse(const ApiContext& context, Date date, Panel (&panels)[kMaxPanels])
    : context_(context),
      date_(date),
      start_(context.zone.midnight(date)),
      end_(context.zone.midnight(add_days(date, 1))),
      panels_(panels),
      frame_(end_) {
    std::fill(std::begin(panels), std::end(panels), Panel{});
}

bool Timelapse::is_whole() const { return start_ >= first_whole_day(context_.history); }

void Timelapse::write_day(Json& json) {
    write_panels(json);
    json.key("frames").begin_array();
    if (is_whole()) prepare();
}

bool Timelapse::write_next(Json& json) {
    if (frame_ > last_frame_) {
        json.end_array();
        return false;
    }
    if (count_frame()) write_frame(json);
    frame_ += kFrameSeconds;
    return true;
}

void Timelapse::write_scale(Json& json) const {
    json.key("scale");
    write_panel_scale(json, context_);
}

void Timelapse::write_dates(Json& json) {
    write_date(json, "date", date_);
    json.key("title").string(long_date(date_).view());
    Time first_shown = first_whole_day(context_.history);
    if (context_.card && context_.card->first_replay) {
        first_shown = std::min(first_shown, context_.zone.midnight(*context_.card->first_replay));
    }
    const Date today = context_.zone.date(context_.now);
    std::optional<Date> first, previous, next;
    Time midnight = first_shown - 1;
    while (const DayRecord* day = context_.history.next_day(midnight)) {
        const Date date = context_.zone.date(midnight + 12 * kHourSeconds);
        if (!has_panels(*day) || today < date) continue;
        if (!first) first = date;
        if (date < date_) previous = date;
        if (date_ < date && !next) next = date;
    }
    write_date(json, "first", first);
    write_date(json, "prev", previous);
    write_date(json, "next", next);
}

void Timelapse::write_panels(Json& json) {
    const PanelNumbers numbers(context_.history, context_.roof);
    json.key("panels").begin_array();
    while (count_ < numbers.count()) {
        int index = 0;
        while (numbers.number(index) != count_ + 1) ++index;
        const PanelInfo panel = context_.history.panel(index);
        panels_[panel.id].shown = true;
        ids_[count_++] = panel.id;
        json.begin_object();
        json.key("sn").string(panel.serial);
        json.key("number").integer(count_);
        json.end_object();
    }
    json.end_array();
}

void Timelapse::prepare() {
    Time longest_delay = 0;
    each_sample(start_ - kPanelLookback, end_, [&](const PanelSample& sample, Time polled) {
        if (sample.measured < start_) {
            const Time day = context_.zone.day_start(sample.measured);
            panels_[sample.id].counter.count(sample, static_cast<uint32_t>(day), nullptr);
            return true;
        }
        const Time frame = sample.measured / kFrameSeconds * kFrameSeconds;
        frame_ = std::min(frame_, frame);
        last_frame_ = std::max(last_frame_, frame);
        longest_delay = std::max(longest_delay, polled - sample.measured);
        return true;
    });
    longest_delay_ = longest_delay;
}

bool Timelapse::count_frame() {
    bool any = false;
    each_sample(frame_, frame_ + kFrameSeconds, [&](const PanelSample& sample, Time) {
        Panel& panel = panels_[sample.id];
        if (sample.measured >= panel.bad_until) {
            panel.counter.count(sample, static_cast<uint32_t>(start_), &panel.today);
        }
        panel.power_kw = sample.power_kw.value_or(0);
        return any = true;
    });
    for (int i = 0; i < count_; ++i) {
        Panel& panel = panels_[ids_[i]];
        if (panel.counter.low_since() >= frame_) panel.bad_until = recovery(ids_[i]);
    }
    return any;
}

void Timelapse::write_frame(Json& json) {
    json.begin_object();
    json.key("t").integer(frame_);
    json.key("power_w").begin_array();
    for (int i = 0; i < count_; ++i) {
        std::optional<int32_t>& power_kw = panels_[ids_[i]].power_kw;
        json.watts(power_kw);
        power_kw.reset();
    }
    json.end_array();
    json.key("energy_kwh").begin_array();
    for (int i = 0; i < count_; ++i) {
        const PanelDayRecord& today = panels_[ids_[i]].today;
        json.micro(today.known ? std::optional<Micro>(today.energy) : std::nullopt);
    }
    json.end_array();
    json.end_object();
}

uint32_t Timelapse::recovery(uint8_t id) const {
    PanelCounter counter = panels_[id].counter;
    uint32_t back = 0;
    each_sample(frame_ + kFrameSeconds, end_, [&](const PanelSample& sample, Time) {
        if (sample.id != id) return true;
        if (counter.recovers_with(sample)) back = sample.measured;
        counter.count(sample, static_cast<uint32_t>(start_), nullptr);
        return counter.low_since() != 0;
    });
    return back;
}

template <class Visit>
void Timelapse::each_sample(Time from, Time to, Visit visit) const {
    const Time last_poll = std::min(to + longest_delay_, end_ + kCloseSeconds);
    context_.history.visit_readings(from, ReadingVisit([&](const ReadingRecord& reading) {
        for (int i = 0; i < reading.panel_count; ++i) {
            const PanelSample& sample = reading.panels[i];
            if (!panels_[sample.id].shown || sample.measured < from || sample.measured >= to) continue;
            if (!visit(sample, reading.polled)) return false;
        }
        return reading.polled < last_poll;
    }));
}

}
