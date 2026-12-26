#include "solar/card_copy.hpp"

#include <algorithm>
#include <cstdio>
#include <cstdlib>

#include "solar/number.hpp"

namespace solar {
namespace {

constexpr uint64_t kReservedBytes = 1024 * 1024;
/// More than two readings of 64 panels.
constexpr size_t kTailBytes = 12 * 1024;
/// A last row further than this from its file's day was changed by a person. No change of time zone moves it so far.
constexpr int kSameDaySeconds = 2 * kDaySeconds;
constexpr char kNewReplay[] = "replay/new.json";
constexpr size_t kIsoDateLength = 10;
constexpr char kEvents[] = "events.csv";
/// Every reading ends with this row, so it shows how far a file is whole.
constexpr std::string_view kLastRow = "grid";

/// Finds the end of the last whole reading, and when it was polled.
class LastReading final : public Sink {
   public:
    explicit LastReading(size_t from) : position_(from) {}

    bool write(std::string_view piece) override {
        for (char c : piece) {
            ++position_;
            if (c != '\n') {
                line_.append({&c, 1});
                continue;
            }
            const std::string_view line = line_.view();
            const size_t name = line.find(',');
            if (name != line.npos && line.substr(name + 1, kLastRow.size()) == kLastRow) {
                polled = std::strtoll(line_.c_str() + line.rfind(',') + 1, nullptr, 10);
                end = position_;
            }
            line_ = {};
        }
        return true;
    }

    Time polled = 0;
    size_t end = 0;

   private:
    size_t position_;
    Text<128> line_;
};

void put_time(Out& out, const TimeZone& zone, Time time) {
    const LocalTime local = zone.local(time);
    char clock[24];
    std::snprintf(clock, sizeof clock, " %02d:%02d:%02d", local.hour, local.minute, local.second);
    out.put(to_iso(local.date).view());
    out.put(clock);
}

void put_number(Out& out, std::optional<int64_t> value, int decimals) {
    out.put(',');
    if (value) out.put(json_number(*value, decimals).view());
}

}

void CardCopy::step() {
    if (!mounted_) {
        const Card::Mount result = card_.mount();
        if (result == Card::Mount::kNoCard) return finish(CardState::kNoCard);
        if (result == Card::Mount::kWrongFormat) return finish(CardState::kWrongFormat);
        mounted_ = true;
        replays_until_ = 0;
        first_replay_ = find_first_replay();
        if (!find_copied()) return give_up(CardState::kFailing);
    }
    if (!card_.answers()) return give_up(CardState::kNoCard);
    if (card_.free_bytes() < kReservedBytes) return finish(CardState::kFull);
    if (!copy()) return give_up(CardState::kFailing);
    finish(CardState::kSaving);
}

bool CardCopy::copy() { return copy_events() && copy_readings() && copy_replays(); }

void CardCopy::finish(CardState state) {
    const uint64_t free_bytes = mounted_ ? card_.free_bytes() : 0;
    const Guard guard(lock_);
    status_ = {state, free_bytes, mounted_ ? first_replay_ : std::nullopt};
}

void CardCopy::give_up(CardState state) {
    card_.unmount();
    mounted_ = false;
    finish(state);
}

bool CardCopy::find_copied() {
    Time oldest = 0;
    Date date;
    {
        const Guard guard(lock_);
        history_.visit_readings(0, ReadingVisit([&](const ReadingRecord& reading) {
            oldest = reading.polled;
            return false;
        }));
        date = zone_.date(history_.newest());
    }
    copied_ = 0;
    for (const Date first = zone_.date(oldest); oldest && !(date < first); date = add_days(date, -1)) {
        const Name name = day_file(date);
        const size_t size = card_.size(name.c_str()).value_or(0);
        if (size == 0) continue;
        const size_t from = size > kTailBytes ? size - kTailBytes : 0;
        LastReading last(from);
        if (!card_.read(name.c_str(), from, last)) return false;
        const Time midnight = zone_.midnight(date);
        if (last.polled < midnight - kSameDaySeconds || last.polled > midnight + kSameDaySeconds) {
            Name old = name;
            old.append(".old");
            if (!card_.rename(name.c_str(), old.c_str())) return false;
            continue;
        }
        copied_ = last.polled;
        return last.end == size || card_.truncate(name.c_str(), last.end);
    }
    return true;
}

std::optional<Date> CardCopy::find_first_replay() {
    Name folder("replay");
    const Text<16> year = card_.first_name(folder.c_str());
    if (year.empty()) return std::nullopt;
    folder.append("/");
    folder.append(year.view());
    return parse_iso_date(card_.first_name(folder.c_str()).view().substr(0, kIsoDateLength));
}

bool CardCopy::copy_readings() {
    while (true) {
        Time next = 0;
        {
            const Guard guard(lock_);
            if (history_.newest() < copied_) copied_ = history_.newest() - 1;
            history_.visit_readings(copied_, ReadingVisit([&](const ReadingRecord& reading) {
                if (reading.polled > copied_) next = reading.polled;
                return next == 0;
            }));
        }
        if (next == 0) return true;
        const Date date = zone_.date(next);
        const Name name = day_file(date);
        const bool is_new = card_.size(name.c_str()).value_or(0) == 0;
        if (!card_.open(name.c_str(), true)) return false;
        Out out(card_);
        if (is_new) out.put("time,device,power_kw,lifetime_kwh,temperature_c,dc_volts,unix_time\r\n");
        bool more = true;
        while (more && !out.failed()) {
            const Guard guard(lock_);
            more = copy_reading(out, date);
        }
        const bool written = out.finish();
        if (!card_.close() || !written) return false;
    }
}

bool CardCopy::copy_reading(Out& out, Date date) {
    bool copied = false;
    history_.visit_readings(copied_, ReadingVisit([&](const ReadingRecord& reading) {
        if (reading.polled <= copied_) return true;
        copied = zone_.date(reading.polled) == date;
        if (copied) {
            write_reading(out, reading);
            copied_ = reading.polled;
        }
        return false;
    }));
    return copied;
}

void CardCopy::write_reading(Out& out, const ReadingRecord& reading) const {
    const auto start_row = [&](Time time, std::string_view device) {
        put_time(out, zone_, time);
        out.put(',');
        out.put(device);
    };
    const auto end_row = [&](Time time) {
        char text[24];
        std::snprintf(text, sizeof text, ",%lld\r\n", static_cast<long long>(time));
        out.put(text);
    };
    for (int i = 0; i < history_.panel_count(); ++i) {
        const PanelInfo panel = history_.panel(i);
        const PanelSample* const end = reading.panels + reading.panel_count;
        const PanelSample* const sample =
            std::find_if(reading.panels, end, [&](const PanelSample& each) { return each.id == panel.id; });
        if (sample == end) continue;
        start_row(sample->measured, panel.serial);
        put_number(out, sample->power_kw, 6);
        put_number(out, sample->lifetime_kwh, 6);
        put_number(out, sample->temp_c10, 1);
        put_number(out, sample->dc_volts10, 1);
        end_row(sample->measured);
    }
    const SiteReading site = reading.site.value_or(SiteReading{});
    const struct {
        std::string_view name;
        std::optional<Micro> kw, kwh;
    } meters[] = {{"solar", site.solar_kw, site.solar_kwh},
                  {"home", site.home_kw, site.home_kwh},
                  {kLastRow, site.grid_kw, site.grid_kwh}};
    for (const auto& meter : meters) {
        start_row(reading.polled, meter.name);
        put_number(out, meter.kw, 6);
        put_number(out, meter.kwh, 6);
        out.put(",,");
        end_row(reading.polled);
    }
}

bool CardCopy::copy_replays() {
    while (true) {
        Date date;
        {
            const Guard guard(lock_);
            Time midnight = std::max(replays_until_, first_whole_day(history_) - 1);
            const DayRecord* const day = history_.next_day(midnight);
            if (!day || midnight + day->totals.hours * kHourSeconds + kCloseSeconds > copied_) return true;
            replays_until_ = midnight;
            if (!has_panels(*day)) continue;
            date = zone_.date(midnight + 12 * kHourSeconds);
        }
        if (!has_replay(date) && !copy_replay(date)) return false;
    }
}

bool CardCopy::copy_replay(Date date) {
    if (!card_.open(kNewReplay, false)) return false;
    Out out(card_);
    Json json(out);
    const ApiContext context{history_, zone_, polls_, "", copied_};
    Timelapse timelapse(context, date, replayed_);
    json.begin_object();
    bool whole;
    {
        const Guard guard(lock_);
        whole = timelapse.is_whole();
        timelapse.write_day(json);
    }
    bool more = true;
    while (more && !out.failed()) {
        const Guard guard(lock_);
        more = timelapse.write_next(json);
    }
    json.end_object();
    const bool written = out.finish();
    if (!card_.close() || !written) return false;
    if (!whole) return true;
    if (!card_.rename(kNewReplay, replay_file(date).c_str())) return false;
    if (!first_replay_ || date < *first_replay_) first_replay_ = date;
    return true;
}

bool CardCopy::copy_events() {
    if (!clock_.is_set()) return true;
    bool answers = pvs_answers_;
    Text<160> error;
    {
        const Guard guard(lock_);
        if (polls_.last) {
            answers = polls_.ok;
            error = polls_.error;
        }
    }
    if (!start_noted_ && !(start_noted_ = add_event("board started", version_))) return false;
    if (answers == pvs_answers_) return true;
    if (!add_event(answers ? "PVS answers again" : "no reading", error.view())) return false;
    pvs_answers_ = answers;
    return true;
}

bool CardCopy::add_event(const char* event, std::string_view detail) {
    const bool is_new = card_.size(kEvents).value_or(0) == 0;
    if (!card_.open(kEvents, true)) return false;
    Out out(card_);
    if (is_new) out.put("time,event,detail\r\n");
    put_time(out, zone_, clock_.now());
    out.put(',');
    out.put(event);
    out.put(",\"");
    for (char c : detail) out.put(c == '"' ? '\'' : c);
    out.put("\"\r\n");
    const bool written = out.finish();
    return card_.close() && written;
}

bool CardCopy::has_replay(Date date) const { return card_.size(replay_file(date).c_str()).has_value(); }

bool CardCopy::send_replay(Date date, Sink& to) const { return card_.read(replay_file(date).c_str(), 1, to); }

CardCopy::Name CardCopy::day_file(Date date) {
    const DateText day = to_iso(date);
    Name name(day.view().substr(0, 4));
    name.append("/");
    name.append(day.view());
    name.append(".csv");
    return name;
}

CardCopy::Name CardCopy::replay_file(Date date) {
    const DateText day = to_iso(date);
    Name name("replay/");
    name.append(day.view().substr(0, 4));
    name.append("/");
    name.append(day.view());
    name.append(".json");
    return name;
}

}
