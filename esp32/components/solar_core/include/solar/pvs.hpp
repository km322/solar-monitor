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

/// The gate every request passes: true only for "/auth?login" and for "/vars?" with nothing but name=,
/// match= and fmt= parameters, so never set=.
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

/// The reported serial is the configured one or ends with it (at least 5 characters, any case).
bool serial_matches(std::string_view reported, std::string_view configured);
/// The last five characters, the password, as *****.
Serial masked_serial(std::string_view serial);
/// 61845 from "2025.09.04.61845".
std::optional<int> parse_build(std::string_view sw_rev);
inline constexpr int kMinPvs6Build = 61840;

/// "2026-11-12T09:45:00Z"; also with fractional seconds or another offset, and without one as UTC.
std::optional<Time> parse_measured(std::string_view text);
/// Seconds or milliseconds.
std::optional<Time> parse_live_time(std::string_view text);

/// A larger kW or kWh value is garbage: it counts as missing, and decoding a stored one fails, so no sum can
/// overflow.
inline constexpr Micro kMaxStored = 1'000'000'000 * kOne;

struct Identity {
    Serial serial;
    Model model;
    Text<32> software;

    /// The model name starts with "PVS".
    bool is_pvs() const;
};

enum class Source : uint8_t { kLivedata = 0, kMeters = 1 };

/// The whole system at one moment. A value the PVS did not send (or sent as "nan") is empty.
/// Grid: + buying, - sending out. The kWh are lifetime counters.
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

    /// By the "p" or "c" the model name or serial ends in; null if there is none.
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
    /// The PVS's own number, which changes between restarts.
    uint16_t index = 0;
};

/// Everything one poll reads: about 7 KB, so never on a stack.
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

/// Files each variable of any reply under Readings or Identity. Devices are put together by the
/// index in their path, so their fields may arrive in any order.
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

/// Its time is within 20 minutes of `polled` and it has the solar counter, so the meters need not be asked.
bool livedata_usable(const LiveValues& live, Time polled);

}
