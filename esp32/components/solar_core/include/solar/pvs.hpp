#pragma once

#include <optional>
#include <string_view>

#include "solar/types.hpp"
#include "solar/vars.hpp"

namespace solar {

inline constexpr char kIdentityPath[] = "/vars?name=/sys/info/serialnum,/sys/info/model,/sys/info/sw_rev&fmt=obj";
inline constexpr char kLoginPath[] = "/auth?login";
inline constexpr char kUptimePath[] = "/vars?name=/sys/info/uptime&fmt=obj";
inline constexpr char kLivePath[] = "/vars?match=/sys/livedata/&fmt=obj";
inline constexpr char kMetersPath[] = "/vars?match=/sys/devices/meter/&fmt=obj";
inline constexpr char kPanelsPath[] = "/vars?match=/sys/devices/inverter/&fmt=obj";

/// The gate that every request passes: only "/auth?login", and "/vars?" with nothing but name=, match= and fmt=, so
/// never set=, which changes the PVS.
constexpr bool request_allowed(std::string_view path) {
    if (path == kLoginPath) return true;
    constexpr std::string_view kVars = "/vars?";
    if (path.substr(0, kVars.size()) != kVars) return false;
    for (char c : path) {
        if (c <= ' ' || c > '~') return false;
    }
    path.remove_prefix(kVars.size());
    while (true) {
        const std::string_view field = path.substr(0, path.find('&'));
        const std::string_view name = field.substr(0, field.find('='));
        if (name != "name" && name != "match" && name != "fmt") return false;
        if (field.size() == path.size()) return true;
        path.remove_prefix(field.size() + 1);
    }
}
static_assert(request_allowed(kIdentityPath) && request_allowed(kUptimePath) && request_allowed(kLivePath) &&
              request_allowed(kMetersPath) && request_allowed(kPanelsPath) && request_allowed(kLoginPath));
static_assert(!request_allowed("/vars?set=/sys/x=1") && !request_allowed("/vars?name=/sys/x&set=/sys/x=1") &&
              !request_allowed("/vars?name=a&") && !request_allowed("/vars") && !request_allowed("/auth?logout") &&
              !request_allowed("/cgi-bin/dl_cgi?Command=Stop") && !request_allowed("/vars?name=a HTTP/1.1"));

inline constexpr size_t kPasswordLength = 5;

/// Whether the reported serial is the configured one or ends with it, in any case. It takes at least 5 characters.
bool serial_matches(std::string_view reported, std::string_view configured);

/// With ***** for the last 5 characters, which are the password.
Serial masked_serial(const Serial& serial);

/// 61845 from "2025.09.04.61845".
std::optional<int> parse_build(std::string_view sw_rev);
/// The first with the local API.
inline constexpr int kMinPvs6Build = 61840;

/// "2026-11-12T09:45:00Z", also with fractional seconds or another offset. A time without one is UTC.
std::optional<Time> parse_measured(std::string_view text);
/// Seconds, or milliseconds as some firmware sends them.
std::optional<Time> parse_live_time(std::string_view text);

/// A larger kW or kWh value is garbage and counts as missing, so no sum can overflow.
inline constexpr Micro kMaxStored = 1'000'000'000 * kOne;

struct Identity {
    Serial serial;
    Model model;
    Text<32> software;

    bool is_pvs() const;
};

enum class Source : uint8_t { kLivedata = 0, kMeters = 1 };

/// The whole system at one moment. A value that the PVS did not send, or sent as "nan", is empty. Grid power is above 0
/// when buying. The kWh are lifetime counters.
struct SiteReading {
    Source source = Source::kLivedata;
    std::optional<Time> pvs_time;
    std::optional<Micro> solar_kw, grid_kw, home_kw;
    std::optional<Micro> solar_kwh, grid_kwh, home_kwh;
};

struct LiveValues {
    int found = 0;
    std::optional<Time> time;
    std::optional<Micro> solar_kw, grid_kw, home_kw, battery_kw;
    std::optional<Micro> solar_kwh, grid_kwh, home_kwh;
};

struct Meters {
    struct Meter {
        Serial serial;
        Model model;
        std::optional<Time> measured;
        std::optional<Micro> kw, net_kwh;
        uint16_t index = 0;
    };
    static constexpr int kMax = 4;
    int count = 0;
    Meter list[kMax];

    /// The one whose model name or serial ends in "p" or "c", or null.
    const Meter* production() const;
    const Meter* consumption() const;
};

struct PanelReading {
    Serial serial;
    Model model;
    std::optional<Time> measured;
    std::optional<Micro> lifetime_kwh;
    /// Millionths of a kW.
    std::optional<int32_t> power_kw;
    /// Tenths of a degree.
    std::optional<int16_t> temp_c10;
    /// Tenths of a volt, rounded as Python's round(v, 1).
    std::optional<uint16_t> dc_volts10;
    /// The PVS's own number for it, which changes when the PVS restarts.
    uint16_t index = 0;
};

/// Everything one poll reads. At 7 KB it is too big for a stack.
struct Readings {
    LiveValues live;
    Meters meters;
    int panel_count = 0;
    PanelReading panels[kMaxPanels];

    void clear();
    /// By serial number, as the Python app lists them.
    void sort_panels();
};

/// These file one variable where it belongs; false if it isn't one of theirs.
bool file_identity(Identity& identity, std::string_view name, std::string_view value);
bool file_live(LiveValues& live, std::string_view name, std::string_view value);

/// Files each variable of any reply where it belongs. The fields of a device may arrive in any order.
class ReadingsCollector final : public VarSink {
   public:
    ReadingsCollector(Readings& readings, Identity& identity) : readings_(readings), identity_(identity) {}
    void on_var(std::string_view name, std::string_view value) override;
    /// Seconds, in millionths.
    std::optional<Micro> uptime_s;

   private:
    Readings& readings_;
    Identity& identity_;
};

/// Livedata when livedata_usable(), else the meters (home = solar + grid), else nothing.
std::optional<SiteReading> site_reading(const Readings& readings, Time polled);

/// It has the solar counter and is from within 20 minutes of `polled`.
bool livedata_usable(const LiveValues& live, Time polled);

}
