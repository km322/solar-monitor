#include "solar/history_store.hpp"

#include <algorithm>

#include "bytes.hpp"
#include "solar/number.hpp"

namespace solar {
namespace {

constexpr uint32_t kStateSectors = 4;
constexpr uint32_t kMinSectors = 16;
constexpr uint8_t kGridSeen = 1;

void add_to(std::optional<Micro>& sum, Micro energy) { sum = sum.value_or(0) + energy; }

void raise(std::optional<Micro>& peak, Micro energy) { peak = std::max(peak.value_or(energy), energy); }

template <class Number>
std::optional<Number> in_steps(std::optional<Number> value, Number step) {
    if (value) *value = static_cast<Number>(divide_rounded(*value, step) * step);
    return value;
}

template <size_t N>
void read_text(ByteReader& in, Text<N>& text) {
    const auto* bytes = reinterpret_cast<const char*>(in.take(N));
    if (!bytes) return;
    const std::string_view whole(bytes, N - 1);
    text.assign(whole.substr(0, whole.find('\0')));
}

}

Layout Layout::for_size(size_t flash_bytes) {
    const size_t sectors = flash_bytes / kSectorBytes;
    if (sectors < kMinSectors) return {};
    const size_t days = sectors * 15 / 32;
    return {kStateSectors, static_cast<uint16_t>(days), static_cast<uint16_t>(sectors - kStateSectors - days)};
}

HistoryStore::HistoryStore(Flash& flash, const TimeZone& zone)
    : flash_(flash),
      zone_(zone),
      state_log_(flash, LogKind::kState, kStateVersion),
      day_log_(flash, LogKind::kDays, kDayVersion),
      reading_log_(flash, LogKind::kReadings, kReadingVersion),
      engine_(zone) {}

void HistoryStore::open() {
    layout_ = Layout::for_size(flash_.size());
    state_log_.open(0, layout_.state);
    const Layout stored = load_state();
    const bool valid = stored.state == layout_.state && stored.days && stored.readings;
    if (valid && stored.bytes() <= flash_.size()) layout_ = stored;
    day_log_.open(layout_.state, layout_.days);
    reading_log_.open(layout_.state + layout_.days, layout_.readings);
    const size_t former = (size_t{stored.state} + stored.days) * kSectorBytes;
    if (valid && former >= flash_.size() && stored.bytes() <= flash_.readable()) take_over(stored);
    replay();
}

void HistoryStore::take_over(const Layout& former) {
    SectorLog readings(flash_, LogKind::kReadings, kReadingVersion);
    readings.open(former.state + former.days, former.readings);
    if (reading_log_.take_over(readings)) write_state();
}

Layout HistoryStore::load_state() {
    SectorLog::Record record, newest;
    for (bool found = state_log_.first(record); found; found = state_log_.next(record)) {
        if (record.version == kStateVersion && record.size == kStateBytes) newest = record;
    }
    if (!newest.payload) return {};
    ByteReader in(newest.payload, newest.size);
    Layout stored;
    for (uint16_t* sectors : {&stored.state, &stored.days, &stored.readings}) {
        *sectors = static_cast<uint16_t>(in.fixed(2));
    }
    has_grid_ = in.fixed(1) & kGridSeen;
    panel_count_ = std::min(static_cast<int>(in.fixed(1)), kMaxPanels);
    read_text(in, configured_host_);
    read_text(in, pvs_host_);
    for (Model& model : models_) read_text(in, model);
    for (int id = 0; id < panel_count_; ++id) {
        Panel& panel = panels_[id];
        PanelSample& last = panel.last;
        last.id = static_cast<uint8_t>(id);
        panel.model = static_cast<uint8_t>(std::min<uint64_t>(in.fixed(2), kMaxModels));
        read_text(in, panel.serial);
        panel.first_seen = static_cast<uint32_t>(in.fixed(4));
        last.measured = static_cast<uint32_t>(in.fixed(4));
        last.power_kw = static_cast<int32_t>(in.fixed_signed(4));
        last.lifetime_kwh = in.fixed_signed(8);
        last.temp_c10 = static_cast<int16_t>(in.fixed_signed(2));
        last.dc_volts10 = static_cast<uint16_t>(in.fixed(2));
        const uint64_t known = in.fixed(2);
        if (!(known & 1)) last.power_kw.reset();
        if (!(known & 2)) last.lifetime_kwh.reset();
        if (!(known & 4)) last.temp_c10.reset();
        if (!(known & 8)) last.dc_volts10.reset();
        panel.saved_last = true;
    }
    return stored;
}

bool HistoryStore::write_state() {
    std::fill(std::begin(buffer_), std::end(buffer_), uint8_t{0});
    ByteWriter out(buffer_, sizeof buffer_);
    for (uint16_t sectors : {layout_.state, layout_.days, layout_.readings}) out.fixed(sectors, 2);
    out.fixed(has_grid_ ? kGridSeen : 0, 1);
    out.fixed(static_cast<uint64_t>(panel_count_), 1);
    out.bytes(configured_host_.c_str(), kHostBytes);
    out.bytes(pvs_host_.c_str(), kHostBytes);
    for (const Model& model : models_) out.bytes(model.c_str(), kModelBytes);
    for (int id = 0; id < panel_count_; ++id) {
        const Panel& panel = panels_[id];
        const PanelSample& last = panel.last;
        out.fixed(panel.model, 2);
        out.bytes(panel.serial.c_str(), kSerialBytes);
        out.fixed(panel.first_seen, 4);
        out.fixed(last.measured, 4);
        out.fixed(static_cast<uint64_t>(last.power_kw.value_or(0)), 4);
        out.fixed(static_cast<uint64_t>(last.lifetime_kwh.value_or(0)), 8);
        out.fixed(static_cast<uint64_t>(last.temp_c10.value_or(0)), 2);
        out.fixed(last.dc_volts10.value_or(0), 2);
        out.fixed((last.power_kw ? 1 : 0) | (last.lifetime_kwh ? 2 : 0) | (last.temp_c10 ? 4 : 0) |
                      (last.dc_volts10 ? 8 : 0),
                  2);
    }
    state_changed_ = !state_log_.append(newest_, buffer_, sizeof buffer_) &&
                     !state_log_.append(newest_, buffer_, sizeof buffer_);
    if (state_changed_) return false;
    for (Panel& panel : panels_) panel.saved_last = true;
    return true;
}

void HistoryStore::replay() {
    newest_ = 0;
    latest_.reset();
    std::fill(std::begin(below_zero_), std::end(below_zero_), BelowZeroHour{});
    below_zero_hour_ = 0;
    uint32_t closed_until = 0;
    engine_.begin(0);
    each_day(UINT32_MAX, [&](const DayView& day) {
        closed_until = static_cast<uint32_t>(day.end());
        return true;
    });
    engine_.begin(closed_until);
    decoding_ = SectorValues{};
    each_reading(0, [&](const SectorLog::Record&) {
        if (reading_.polled > newest_) count_reading();
        return true;
    });
    writing_ = decoding_;
    engine_.update();
    for (Panel& panel : panels_) {
        if (panel.last.measured || panel.first_seen <= newest_ + kDaySeconds) continue;
        panel.first_seen = 0;
        state_changed_ = true;
    }
    list_panels();
}

ReadingStore::Added HistoryStore::add(Time polled, const Readings& readings) {
    if (polled <= newest_) return Added::kTooOld;
    gather(polled, readings);
    if (state_changed_ && !write_state()) return Added::kFlashError;
    if (!append_reading()) return Added::kFlashError;
    count_reading();
    engine_.update();
    for (int id = 0; id < panel_count_; ++id) {
        const Panel& panel = panels_[id];
        if (!panel.saved_last && panel.last.measured + kDaySeconds < newest_) state_changed_ = true;
    }
    return Added::kStored;
}

void HistoryStore::gather(Time polled, const Readings& readings) {
    const PanelReading* by_id[kMaxPanels] = {};
    for (const bool new_ones : {false, true}) {
        for (int i = 0; i < readings.panel_count; ++i) {
            const PanelReading& panel = readings.panels[i];
            if (panel.serial.empty() || !panel.measured || *panel.measured <= 0) continue;
            if (*panel.measured > polled + kFutureSeconds) continue;
            int id = known_panel(panel.serial);
            if (id < 0 && new_ones) id = add_panel(panel, by_id);
            if (id >= 0 && *panel.measured > panels_[id].last.measured) by_id[id] = &panel;
        }
    }
    reading_.polled = static_cast<uint32_t>(polled);
    reading_.site = site_reading(readings, polled);
    reading_.panel_count = 0;
    for (int id = 0; id < panel_count_; ++id) {
        if (!by_id[id]) continue;
        const PanelReading& panel = *by_id[id];
        const uint8_t model = model_index(panel.model);
        if (model != panels_[id].model) state_changed_ = true;
        panels_[id].model = model;
        reading_.panels[reading_.panel_count++] = {static_cast<uint8_t>(id),
                                                   static_cast<uint32_t>(*panel.measured),
                                                   in_steps(panel.power_kw, kPanelPowerStep),
                                                   in_steps(panel.lifetime_kwh, kPanelEnergyStep),
                                                   panel.temp_c10,
                                                   panel.dc_volts10};
    }
}

int HistoryStore::known_panel(const Serial& serial) const {
    const Panel* const end = panels_ + panel_count_;
    const Panel* const found = std::find_if(panels_, end, [&](const Panel& panel) { return panel.serial == serial; });
    return found == end ? -1 : static_cast<int>(found - panels_);
}

int HistoryStore::add_panel(const PanelReading& panel, const PanelReading* const (&heard)[kMaxPanels]) {
    int id = panel_count_;
    if (id == kMaxPanels) {
        int oldest = -1;
        for (int i = 0; i < kMaxPanels; ++i) {
            if (!heard[i] && (oldest < 0 || panels_[i].last.measured < panels_[oldest].last.measured)) oldest = i;
        }
        if (oldest < 0 || panels_[oldest].last.measured + Time{kDaySeconds} >= *panel.measured) return -1;
        id = oldest;
        engine_.forget_panel(static_cast<uint8_t>(id));
    } else {
        ++panel_count_;
    }
    panels_[id] = Panel{};
    panels_[id].serial = panel.serial;
    panels_[id].first_seen = static_cast<uint32_t>(*panel.measured);
    state_changed_ = true;
    return id;
}

uint8_t HistoryStore::model_index(const Model& model) {
    if (model.empty()) return kMaxModels;
    for (uint8_t i = 0; i < kMaxModels; ++i) {
        if (models_[i] == model) return i;
    }
    for (uint8_t i = 0; i < kMaxModels; ++i) {
        const bool used =
            std::any_of(panels_, panels_ + panel_count_, [i](const Panel& p) { return p.model == i; });
        if (used) continue;
        models_[i] = model;
        state_changed_ = true;
        return i;
    }
    return kMaxModels;
}

bool HistoryStore::append_reading() {
    for (int attempt = 0; attempt < 2; ++attempt) {
        size_t size = encode_reading(reading_, writing_, buffer_, sizeof buffer_);
        if (!reading_log_.fits(size)) {
            reading_log_.end_sector();
            writing_ = SectorValues{};
            size = encode_reading(reading_, writing_, buffer_, sizeof buffer_);
        }
        if (reading_log_.append(reading_.polled, buffer_, size)) return true;
    }
    return false;
}

void HistoryStore::count_reading() {
    newest_ = reading_.polled;
    if (reading_.site) {
        latest_ = StoredReading{newest_, *reading_.site};
        if (reading_.site->grid_kwh && !has_grid_) has_grid_ = state_changed_ = true;
        if (reading_.site->home_kw) count_below_zero(*reading_.site->home_kw);
    }
    drop_former_panels();
    bool unlisted = false;
    for (int i = 0; i < reading_.panel_count; ++i) {
        const PanelSample& sample = reading_.panels[i];
        Panel& panel = panels_[sample.id];
        if (!panel.first_seen) {
            panel.first_seen = sample.measured;
            state_changed_ = true;
        }
        if (sample.measured <= panel.last.measured) continue;
        unlisted |= !panel.last.measured;
        panel.last = sample;
        panel.saved_last = false;
    }
    if (unlisted) list_panels();
    engine_.add(reading_, *this, day_);
}

void HistoryStore::drop_former_panels() const {
    const auto end = std::remove_if(
        reading_.panels, reading_.panels + reading_.panel_count, [this](const PanelSample& sample) {
            return sample.id >= panel_count_ || sample.measured < panels_[sample.id].first_seen;
        });
    reading_.panel_count = static_cast<int>(end - reading_.panels);
}

void HistoryStore::count_below_zero(Micro home_kw) {
    if (home_kw >= kNegativeHomeKw) return;
    const uint32_t hour = newest_ / kHourSeconds;
    const uint32_t kept = hour < kBelowZeroHours ? 0 : hour - kBelowZeroHours;
    for (uint32_t h = std::max(below_zero_hour_, kept) + 1; h <= hour; ++h) {
        below_zero_[h % kBelowZeroHours] = BelowZeroHour{};
    }
    below_zero_hour_ = hour;
    BelowZeroHour& entry = below_zero_[hour % kBelowZeroHours];
    entry.lowest = std::min(entry.lowest, static_cast<int32_t>(std::max<Micro>(home_kw, INT32_MIN)));
    entry.last_second = static_cast<uint16_t>(newest_ % kHourSeconds);
    ++entry.count;
}

void HistoryStore::list_panels() {
    listed_ = 0;
    for (int id = 0; id < panel_count_; ++id) {
        if (panels_[id].last.measured) order_[listed_++] = static_cast<uint8_t>(id);
    }
    std::sort(order_, order_ + listed_,
              [this](uint8_t a, uint8_t b) { return panels_[a].serial.view() < panels_[b].serial.view(); });
}

void HistoryStore::on_day_over(const DayRecord& day) {
    const size_t size = encode_day(day, buffer_, sizeof buffer_);
    if (!day_log_.append(day.totals.start, buffer_, size)) day_log_.append(day.totals.start, buffer_, size);
}

void HistoryStore::drop_after(Time now) {
    for (Panel& panel : panels_) {
        if (panel.last.measured > now) panel.last = PanelSample{};
        if (panel.first_seen > now) panel.first_seen = 0;
    }
    if (!write_state()) return;
    std::optional<SectorLog::Record> first_bad;
    each_day(0, [&](const DayView& day) {
        if (day.stored && day.end() > now) first_bad = *day.stored;
        return day.stored && !first_bad;
    });
    if (first_bad && !day_log_.withdraw_from(*first_bad)) return;
    first_bad.reset();
    each_reading(0, [&](const SectorLog::Record& record) {
        if (reading_.polled > now) first_bad = record;
        return !first_bad;
    });
    if (first_bad && !reading_log_.withdraw_from(*first_bad)) return;
    replay();
}

void HistoryStore::remember_pvs_host(const Host& host) {
    if (host == pvs_host_) return;
    pvs_host_ = host;
    write_state();
}

void HistoryStore::set_configured_host(const Host& host) {
    if (host == configured_host_) return;
    configured_host_ = host;
    pvs_host_ = Host{};
    write_state();
}

template <class Visit>
void HistoryStore::each_day(Time from, Visit visit) const {
    uint32_t newest = 0;
    SectorLog::Record record;
    const auto start = static_cast<uint32_t>(std::clamp<Time>(from - 2 * kDaySeconds, 0, UINT32_MAX));
    for (bool found = day_log_.seek(start, record); found; found = day_log_.next(record)) {
        const std::optional<DayTotals> totals = decode_totals(record.payload, record.size, record.version);
        if (!totals || totals->start <= newest) continue;
        newest = totals->start;
        if (!visit(DayView{*totals, &record})) return;
    }
    for (int index : {1, 0}) {
        if (engine_.open_day(index, day_) && !visit(DayView{day_.totals, nullptr})) return;
    }
}

template <class Visit>
void HistoryStore::each_reading(Time from, Visit visit) const {
    uint32_t lost_sector = 0;
    SectorLog::Record record;
    const auto start = static_cast<uint32_t>(std::clamp<Time>(from, 0, UINT32_MAX));
    for (bool found = reading_log_.seek(start, record); found; found = reading_log_.next(record)) {
        if (record.first_in_sector) decoding_ = SectorValues{};
        if (record.after_damage || record.sequence == lost_sector) continue;
        if (!decode_reading(record.payload, record.size, record.version, decoding_, reading_)) {
            lost_sector = record.sequence;
        } else if (!visit(record)) {
            return;
        }
    }
}

const DayRecord& HistoryStore::whole_day(const DayView& day) const {
    if (day.stored) decode_day(day.stored->payload, day.stored->size, day.stored->version, day_);
    return day_;
}

std::optional<Time> HistoryStore::first_day() const {
    std::optional<Time> first;
    each_day(0, [&](const DayView& day) {
        if (day.totals.readings) first = zone_.day_start(day.noon());
        return !first;
    });
    return first;
}

Energy HistoryStore::energy(Time from, Time to) const {
    Energy sum;
    int full_hours = 0;
    each_day(from, [&](const DayView& day) {
        const DayTotals& totals = day.totals;
        if (totals.start >= to) return false;
        if (day.end() <= from) return true;
        if (totals.start >= from && day.end() <= to) {
            if (totals.flags & DayTotals::kSolar) add_to(sum.solar, totals.solar);
            if (totals.flags & DayTotals::kHome) add_to(sum.home, totals.home);
            if (totals.flags & DayTotals::kGrid) add_to(sum.grid, totals.grid);
            sum.estimated |= (totals.flags & DayTotals::kEstimated) != 0;
            full_hours += totals.full_hours;
            return true;
        }
        const DayRecord& whole = whole_day(day);
        for (int i = 0; i < totals.hours; ++i) {
            const Time start = Time{totals.start} + i * kHourSeconds;
            if (start < from || start >= to) continue;
            const HourRecord& hour = whole.hours[i];
            if (hour.flags & kHourSolar) add_to(sum.solar, hour.solar);
            if (hour.flags & kHourHome) add_to(sum.home, hour.home);
            if (hour.flags & kHourGrid) add_to(sum.grid, hour.grid);
            sum.estimated |= (hour.flags & kHourEstimated) != 0;
            full_hours += (hour.flags & kHourFull) != 0;
        }
        return true;
    });
    sum.complete = Time{full_hours} * kHourSeconds >= to - from;
    return sum;
}

Peaks HistoryStore::peaks(Time from, Time to) const {
    Peaks peaks;
    each_day(from, [&](const DayView& day) {
        const DayTotals& totals = day.totals;
        if (day.noon() >= to) return false;
        if (day.noon() < from) return true;
        if (totals.flags & DayTotals::kTopHour) raise(peaks.hour, totals.top_hour);
        if (totals.flags & (DayTotals::kSolar | DayTotals::kHome) && !(totals.flags & DayTotals::kEstimated)) {
            raise(peaks.day, std::max(totals.solar, totals.home));
        }
        return true;
    });
    return peaks;
}

bool HistoryStore::site_read_on(Time midnight) const {
    bool read = false;
    each_day(midnight, [&](const DayView& day) {
        const bool found = day.end() > midnight + 12 * kHourSeconds;
        if (found) read = day.totals.start <= midnight + 12 * kHourSeconds && day.totals.readings;
        return !found;
    });
    return read;
}

std::optional<BelowZero> HistoryStore::home_below_zero(Time since) const {
    BelowZero found;
    const Time newest = below_zero_hour_;
    for (Time hour = std::max<Time>({since / kHourSeconds, newest - kBelowZeroHours + 1, 0}); hour <= newest; ++hour) {
        const BelowZeroHour& entry = below_zero_[hour % kBelowZeroHours];
        if (!entry.count) continue;
        found.count += entry.count;
        found.lowest_kw = std::min<Micro>(found.lowest_kw, entry.lowest);
        found.last = hour * kHourSeconds + entry.last_second;
    }
    if (!found.count) return std::nullopt;
    return found;
}

std::optional<Time> HistoryStore::producing_since(Time now) const { return engine_.producing_since(now); }

PanelInfo HistoryStore::panel(int index) const {
    const uint8_t id = order_[index];
    const Panel& panel = panels_[id];
    return {id,
            panel.serial.view(),
            panel.model < kMaxModels ? models_[panel.model].view() : std::string_view{},
            panel.first_seen,
            panel.last,
            engine_.made_energy(id)};
}

PanelDay HistoryStore::panel_day(uint8_t id, Time midnight) const {
    PanelDay result;
    each_day(midnight, [&](const DayView& day) {
        const Time noon = midnight + 12 * kHourSeconds;
        if (day.end() <= noon) return true;
        if (day.totals.start > noon || day.end() <= panels_[id].first_seen) return false;
        const PanelDayRecord& panel = whole_day(day).panels[id];
        if (panel.known) result.kwh = panel.energy;
        result.estimated = panel.estimated;
        result.reported = panel.reported;
        return false;
    });
    return result;
}

PanelPeaks HistoryStore::panel_peaks(Time from) const {
    PanelPeaks peaks;
    each_day(from, [&](const DayView& day) {
        if (day.totals.start < from) return true;
        peaks.power_kw = std::max(peaks.power_kw, static_cast<int32_t>(day.totals.top_power));
        peaks.day_kwh = std::max<Micro>(peaks.day_kwh, day.totals.top_panel);
        return true;
    });
    return peaks;
}

void HistoryStore::visit_readings(Time from, const ReadingVisitor& visitor) const {
    each_reading(from - kFutureSeconds, [&](const SectorLog::Record&) {
        drop_former_panels();
        return visitor.on_reading(reading_);
    });
}

std::optional<Time> HistoryStore::readings_gone_before() const {
    std::optional<Time> oldest;
    each_reading(0, [&](const SectorLog::Record& record) {
        if (record.sequence > 1) oldest = reading_.polled;
        return false;
    });
    return oldest;
}

const DayRecord* HistoryStore::next_day(Time& after) const {
    const DayRecord* next = nullptr;
    each_day(after, [&](const DayView& day) {
        if (day.totals.start <= after) return true;
        after = day.totals.start;
        next = &whole_day(day);
        return false;
    });
    return next;
}

}
