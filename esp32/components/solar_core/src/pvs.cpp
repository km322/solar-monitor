#include "solar/pvs.hpp"

#include <algorithm>
#include <cstdlib>
#include <limits>

#include "solar/number.hpp"
#include "solar/timezone.hpp"
#include "text.hpp"

namespace solar {
namespace {

constexpr int kLiveMaxAgeSeconds = 20 * 60;

/// Nothing for a time that a stored reading cannot hold.
std::optional<Time> storable(Time time) {
    if (time < 0 || time > UINT32_MAX) return std::nullopt;
    return time;
}

std::optional<int> take_two_digits(std::string_view& text, int limit) {
    const std::optional<int> value = text.size() < 2 ? std::nullopt : parse_digits(text.substr(0, 2));
    if (!value || *value >= limit) return std::nullopt;
    text.remove_prefix(2);
    return value;
}

bool take(std::string_view& text, char c) {
    if (text.empty() || text[0] != c) return false;
    text.remove_prefix(1);
    return true;
}

bool take_prefix(std::string_view& text, std::string_view prefix) {
    if (!starts_with(text, prefix)) return false;
    text.remove_prefix(prefix.size());
    return true;
}

std::optional<int> take_offset(std::string_view& text) {
    if (text.empty() || take(text, 'Z')) return 0;
    const bool west = text[0] == '-';
    if (!west && text[0] != '+') return std::nullopt;
    text.remove_prefix(1);
    const std::optional<int> hours = take_two_digits(text, 24);
    take(text, ':');
    const std::optional<int> minutes = text.empty() ? 0 : take_two_digits(text, 60);
    if (!hours || !minutes) return std::nullopt;
    const int seconds = *hours * kHourSeconds + *minutes * 60;
    return west ? -seconds : seconds;
}

template <typename T>
std::optional<T> narrowed(std::optional<int64_t> value) {
    if (!value || *value < std::numeric_limits<T>::min() || *value > std::numeric_limits<T>::max()) {
        return std::nullopt;
    }
    return static_cast<T>(*value);
}

std::optional<Micro> plausible(std::optional<Micro> value) {
    return value && *value >= -kMaxStored && *value <= kMaxStored ? value : std::nullopt;
}

std::optional<Micro> parse_plausible(std::string_view text) { return plausible(parse_micro(text)); }

std::optional<int64_t> parse_tenths(std::string_view text) {
    const std::optional<Micro> value = parse_micro(text);
    if (!value) return std::nullopt;
    return python_round(*value, 6, 1);
}

const Meters::Meter* meter_ending(const Meters& meters, char ending) {
    const auto letter = [](const Meters::Meter& meter) {
        for (std::string_view text : {meter.model.view(), meter.serial.view()}) {
            text = trimmed(text);
            const char last = text.empty() ? '\0' : lower(text.back());
            if (last == 'p' || last == 'c') return last;
        }
        return '\0';
    };
    const Meters::Meter* found = nullptr;
    for (int i = 0; i < meters.count; ++i) {
        const Meters::Meter& meter = meters.list[i];
        if (letter(meter) == ending && (!found || meter.serial.view() >= found->serial.view())) found = &meter;
    }
    return found;
}

template <typename Device>
Device* device_with(Device* devices, int& count, int room, uint16_t index) {
    Device* const end = devices + count;
    Device* const found = std::find_if(devices, end, [&](const Device& device) { return device.index == index; });
    if (found != end) return found;
    if (count == room) return nullptr;
    *end = {};
    end->index = index;
    ++count;
    return end;
}

struct DeviceField {
    uint16_t index;
    std::string_view name;
};

std::optional<DeviceField> split_device(std::string_view path) {
    const size_t slash = path.find('/');
    if (slash == path.npos) return std::nullopt;
    const std::optional<uint16_t> index = narrowed<uint16_t>(parse_digits(path.substr(0, slash)));
    if (!index) return std::nullopt;
    return DeviceField{*index, path.substr(slash + 1)};
}

void file_meter(Meters& meters, const DeviceField& field, std::string_view value) {
    Meters::Meter* const meter = device_with(meters.list, meters.count, Meters::kMax, field.index);
    if (!meter) return;
    if (field.name == "sn") meter->serial.assign(value);
    if (field.name == "prodMdlNm") meter->model.assign(value);
    if (field.name == "msmtEps") meter->measured = parse_measured(value);
    if (field.name == "p3phsumKw") meter->kw = parse_plausible(value);
    if (field.name == "netLtea3phsumKwh") meter->net_kwh = parse_plausible(value);
}

void file_panel(Readings& readings, const DeviceField& field, std::string_view value) {
    PanelReading* const panel = device_with(readings.panels, readings.panel_count, kMaxPanels, field.index);
    if (!panel) return;
    if (field.name == "sn") panel->serial.assign(value);
    if (field.name == "prodMdlNm") panel->model.assign(value);
    if (field.name == "msmtEps") panel->measured = parse_measured(value);
    if (field.name == "p3phsumKw") panel->power_kw = narrowed<int32_t>(parse_micro(value));
    if (field.name == "ltea3phsumKwh") panel->lifetime_kwh = parse_plausible(value);
    if (field.name == "tHtsnkDegc") panel->temp_c10 = narrowed<int16_t>(parse_tenths(value));
    if (field.name == "vMppt1V") panel->dc_volts10 = narrowed<uint16_t>(parse_tenths(value));
}

std::optional<Micro> sum(std::optional<Micro> a, std::optional<Micro> b) {
    if (!a || !b) return std::nullopt;
    return plausible(*a + *b);
}

}

bool serial_matches(std::string_view reported, std::string_view configured) {
    reported = trimmed(reported);
    configured = trimmed(configured);
    if (configured.size() < kPasswordLength || reported.size() < configured.size()) return false;
    return same_ignoring_case(reported.substr(reported.size() - configured.size()), configured);
}

Serial masked_serial(std::string_view serial) {
    char text[kSerialBytes] = {};
    const size_t shown = serial.size() > kPasswordLength ? serial.size() - kPasswordLength : 0;
    const size_t length = serial.copy(text, std::min(shown, sizeof text - 1 - kPasswordLength));
    std::memset(text + length, '*', kPasswordLength);
    return Serial(text);
}

std::optional<int> parse_build(std::string_view sw_rev) {
    return parse_digits(trimmed(sw_rev.substr(sw_rev.rfind('.') + 1)));
}

std::optional<Time> parse_measured(std::string_view text) {
    constexpr size_t kDateLength = 10;
    text = trimmed(text);
    const std::optional<Date> date = parse_iso_date(text.substr(0, kDateLength));
    if (!date) return std::nullopt;
    text.remove_prefix(kDateLength);
    if (!take(text, 'T') && !take(text, ' ')) return std::nullopt;
    const std::optional<int> hours = take_two_digits(text, 24);
    const std::optional<int> minutes = take(text, ':') ? take_two_digits(text, 60) : std::nullopt;
    const std::optional<int> seconds = take(text, ':') ? take_two_digits(text, 60) : std::nullopt;
    if (!hours || !minutes || !seconds) return std::nullopt;
    if (take(text, '.')) text.remove_prefix(std::min(text.find_first_not_of("0123456789"), text.size()));
    const std::optional<int> offset = take_offset(text);
    if (!offset || !text.empty()) return std::nullopt;
    return storable(Time{days_from_epoch(*date)} * kDaySeconds + *hours * kHourSeconds + *minutes * 60 + *seconds -
                    *offset);
}

std::optional<Time> parse_live_time(std::string_view text) {
    const std::optional<Micro> stamp = parse_micro(text);
    if (!stamp || *stamp < kOne) return std::nullopt;
    const Time time = *stamp / kOne;
    return storable(time > UINT32_MAX ? time / 1000 : time);
}

bool Identity::is_pvs() const { return same_ignoring_case(model.view().substr(0, 3), "PVS"); }

const Meters::Meter* Meters::production() const { return meter_ending(*this, 'p'); }
const Meters::Meter* Meters::consumption() const { return meter_ending(*this, 'c'); }

void Readings::clear() {
    live = {};
    meters.count = 0;
    panel_count = 0;
}

void Readings::sort_panels() {
    std::sort(panels, panels + panel_count,
              [](const PanelReading& a, const PanelReading& b) { return a.serial.view() < b.serial.view(); });
}

bool file_identity(Identity& identity, std::string_view name, std::string_view value) {
    if (name == "/sys/info/serialnum") {
        identity.serial.assign(trimmed(value));
    } else if (name == "/sys/info/model") {
        identity.model.assign(trimmed(value));
    } else if (name == "/sys/info/sw_rev") {
        identity.software.assign(trimmed(value));
    } else {
        return false;
    }
    return true;
}

bool file_live(LiveValues& live, std::string_view name, std::string_view value) {
    constexpr struct {
        std::string_view name;
        std::optional<Micro> LiveValues::* field;
    } kFields[] = {
        {"pv_p", &LiveValues::solar_kw},         {"net_p", &LiveValues::grid_kw},
        {"site_load_p", &LiveValues::home_kw},   {"ess_p", &LiveValues::battery_kw},
        {"pv_en", &LiveValues::solar_kwh},       {"net_en", &LiveValues::grid_kwh},
        {"site_load_en", &LiveValues::home_kwh},
    };
    if (!take_prefix(name, "/sys/livedata/")) return false;
    ++live.found;
    if (name == "time") live.time = parse_live_time(value);
    for (const auto& known : kFields) {
        if (name == known.name) live.*known.field = parse_plausible(value);
    }
    return true;
}

void ReadingsCollector::on_var(std::string_view name, std::string_view value) {
    if (file_live(readings_.live, name, value) || file_identity(identity_, name, value)) return;
    if (name == "/sys/info/uptime") {
        uptime_s = parse_micro(value);
    } else if (take_prefix(name, "/sys/devices/meter/")) {
        if (const auto field = split_device(name)) file_meter(readings_.meters, *field, value);
    } else if (take_prefix(name, "/sys/devices/inverter/")) {
        if (const auto field = split_device(name)) file_panel(readings_, *field, value);
    }
}

std::optional<SiteReading> site_reading(const Readings& readings, Time polled) {
    const LiveValues& live = readings.live;
    if (livedata_usable(live, polled)) {
        return SiteReading{Source::kLivedata, live.time,      live.solar_kw, live.grid_kw,
                           live.home_kw,      live.solar_kwh, live.grid_kwh, live.home_kwh};
    }
    const Meters::Meter* const production = readings.meters.production();
    if (!production) return std::nullopt;
    const Meters::Meter* const consumption = readings.meters.consumption();
    SiteReading site;
    site.source = Source::kMeters;
    site.pvs_time = production->measured;
    site.solar_kw = production->kw;
    site.solar_kwh = production->net_kwh;
    if (consumption) {
        site.grid_kw = consumption->kw;
        site.grid_kwh = consumption->net_kwh;
        site.home_kw = sum(site.solar_kw, site.grid_kw);
        site.home_kwh = sum(site.solar_kwh, site.grid_kwh);
    }
    return site;
}

bool livedata_usable(const LiveValues& live, Time polled) {
    return live.time && live.solar_kwh && std::llabs(polled - *live.time) <= kLiveMaxAgeSeconds;
}

}
