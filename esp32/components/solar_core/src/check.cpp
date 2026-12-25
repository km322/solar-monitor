#include "solar/check.hpp"

#include <algorithm>
#include <cstdarg>
#include <cstdio>
#include <cstdlib>

#include "solar/api.hpp"
#include "solar/energy.hpp"
#include "solar/number.hpp"

namespace solar {
namespace {

constexpr Micro kBalanceToleranceKw = 50'000;
constexpr int kStaleSeconds = 15 * 60;
constexpr char kGuestNetworkHelp[] =
    "This board cannot reach the PVS. The most common cause is that the PVS is on the router's GUEST network: most "
    "routers keep guest devices walled off from the main network (and from each other). To fix it, move the PVS to "
    "the main Wi-Fi in the SunStrong Connect app: Profile > Wi-Fi Settings (stand near the PVS; it only joins 2.4 "
    "GHz, so turn on your router's 2.4 GHz or \"legacy devices\" option if it cannot find the network). Then run "
    "this test again.";
constexpr char kHomeBelowZeroExplanation[] =
    "A home can't use less than nothing, so a sensor is reading wrong. This usually means a current sensor on the "
    "PVS is reading backwards, often while something big like the car charger runs. The Home and Grid numbers are "
    "off while it happens; PG&E's own meter and your bill are not affected.";
constexpr const char* kTips[] = {
    "To change the Wi-Fi network, the PVS serial number or the PVS address, hold the board's BOOT button for 5 "
    "seconds and join its own Wi-Fi network, \"Solar Monitor setup\".",
    "If the PVS has been unreachable for a day or more, switch its breaker off for 30 seconds and back on, then wait "
    "15 minutes and run this again.",
};

using Phrase = Text<96>;

Phrase phrase(const char* format, ...) __attribute__((format(printf, 1, 2)));
Phrase phrase(const char* format, ...) {
    char text[96];
    va_list arguments;
    va_start(arguments, format);
    std::vsnprintf(text, sizeof text, format, arguments);
    va_end(arguments);
    return Phrase(text);
}

Phrase in_unit(std::optional<Micro> value, const char* unit) {
    return value ? phrase("%s %s", shown_number(*value, 2).text, unit) : Phrase("n/a");
}
Phrase in_kw(std::optional<Micro> value) { return in_unit(value, "kW"); }
Phrase in_kwh(std::optional<Micro> value) { return in_unit(value, "kWh"); }

Phrase age_text(Time seconds) {
    if (seconds < 0) return Phrase("in the future (PVS clock is ahead)");
    const auto count = [seconds](int unit, int decimals) {
        return shown_number(divide_rounded(seconds * kOne, unit), decimals);
    };
    if (seconds < kHourSeconds) return phrase("%s min ago", count(60, 0).text);
    if (seconds < 2 * kDaySeconds) return phrase("%s hours ago", count(kHourSeconds, 1).text);
    return phrase("%s days ago", count(kDaySeconds, 0).text);
}

Phrase grid_text(std::optional<Micro> kw) {
    if (!kw) return Phrase("n/a");
    if (shown_number(std::llabs(*kw), 2).view() == "0.00") return Phrase("0.00 kW (not buying or sending)");
    return phrase("%s %s", in_kw(std::llabs(*kw)).c_str(), *kw > 0 ? "buying from the grid" : "sending to the grid");
}

const char* or_unknown(std::string_view text) { return text.empty() ? "?" : text.data(); }

enum class Kind : uint8_t { kOk, kWarn, kFail, kNote, kHelp };

class Report {
   public:
    explicit Report(Json& json) : json_(json) { json_.key("steps").begin_array(); }

    void step(const char* title) {
        if (in_step_) json_.end_array().end_object();
        in_step_ = true;
        json_.begin_object().key("title").string(title).key("items").begin_array();
    }
    void finish() { json_.end_array().end_object().end_array(); }

    void add(Kind kind, const char* format, ...) __attribute__((format(printf, 3, 4))) {
        char text[320];
        va_list arguments;
        va_start(arguments, format);
        std::vsnprintf(text, sizeof text, format, arguments);
        va_end(arguments);
        add_text(kind, text);
    }

    void add_text(Kind kind, const char* text) {
        constexpr const char* kNames[] = {"ok", "warn", "fail", "note", "help"};
        failures_ += kind == Kind::kFail;
        warnings_ += kind == Kind::kWarn;
        json_.begin_object().key("kind").string(kNames[static_cast<int>(kind)]).key("text").string(text).end_object();
    }

    void reading(const char* label, const Phrase& value) {
        json_.begin_object().key("kind").string("reading").key("label").string(label);
        json_.key("value").string(value.view()).end_object();
    }

    Json& json() { return json_; }
    int failures() const { return failures_; }
    int warnings() const { return warnings_; }

   private:
    Json& json_;
    int failures_ = 0;
    int warnings_ = 0;
    bool in_step_ = false;
};

class Check {
   public:
    Check(const CheckTools& tools, Report& report) : tools_(tools), client_(tools.client), report_(report) {}

    bool run() {
        Host host;
        if (!locate(host)) return false;
        client_.use(host, tools_.serial);
        client_.set_step_ms(PvsClient::kPollStepMs);
        if (!identify() || !log_in() || !read_all()) return false;
        show_live();
        show_meters();
        show_panels();
        return true;
    }

   private:
    const char* reason() const {
        const std::string_view error = client_.error();
        const size_t colon = error.find(": ");
        return client_.error() + (colon == error.npos ? 0 : colon + 2);
    }

    bool locate(Host& host) {
        report_.step("Finding the PVS");
        if (!tools_.configured.empty()) {
            host = tools_.configured;
            report_.add(Kind::kOk, "Using address %s", host.c_str());
            return true;
        }
        report_.add_text(Kind::kNote, "No address configured; searching the home network (takes a minute or two)...");
        Host other;
        if (find_pvs(tools_.transport, tools_.clock, tools_.scanner, tools_.serial, host, other)) {
            report_.add(Kind::kOk, "Found a PVS at %s", host.c_str());
            return true;
        }
        if (other.empty()) {
            report_.add(Kind::kFail, "No PVS found on this network.");
            report_.add_text(Kind::kHelp, kGuestNetworkHelp);
            return false;
        }
        Identity identity;
        client_.use(other, tools_.serial);
        client_.read_identity(identity);
        report_.add(Kind::kFail, "Found a PVS, but its serial does not match the configured serial: %s (serial %s).",
                    other.c_str(), masked_serial(identity.serial.view()).c_str());
        report_.add_text(Kind::kNote,
                         "Check the serial number on the board's setup page against the label on the PVS.");
        return false;
    }

    bool identify() {
        const char* const host = client_.host().c_str();
        Identity identity;
        report_.step("Reaching it");
        const PvsResult result = client_.read_identity(identity);
        if (client_.outcome() == Reply::Outcome::kUnreachable) {
            report_.add(Kind::kFail, "No answer from %s.", host);
            report_.add_text(Kind::kHelp, kGuestNetworkHelp);
            return false;
        }
        report_.add(Kind::kOk, "%s answers on the secure (HTTPS) port", host);
        report_.step("Identifying it (no password sent)");
        if (result != PvsResult::kOk) {
            fail_identity();
            return false;
        }
        if (!identity.is_pvs()) {
            report_.add(Kind::kFail, "The device at %s is not a PVS (model '%s').", host, identity.model.c_str());
            return false;
        }
        report_.add(Kind::kOk, "%s, serial %s, software %s", identity.model.c_str(),
                    identity.serial.empty() ? "?" : masked_serial(identity.serial.view()).c_str(),
                    or_unknown(identity.software.view()));
        return accept_software(identity) && accept_serial(identity);
    }

    void fail_identity() {
        switch (client_.status()) {
            case 403:
                report_.add(
                    Kind::kFail,
                    "The PVS refused the request (HTTP 403). This usually means old firmware: the local API needs "
                    "PVS6 build %d. Update it from the SunStrong Connect app.",
                    kMinPvs6Build);
                break;
            case 500:
                report_.add(
                    Kind::kFail,
                    "The PVS answered with an internal error (HTTP 500). Its data service may be stuck; try again in "
                    "10 minutes, and if it persists, power-cycle the PVS breaker.");
                break;
            default: report_.add(Kind::kFail, "It answered, but not like a PVS: %s", reason());
        }
    }

    bool accept_software(const Identity& identity) {
        const std::string_view model = identity.model.view();
        const std::optional<int> build = parse_build(identity.software.view());
        if (!build || model.size() < 4 || model[3] != '6') {
            report_.add(Kind::kWarn, "Could not confirm the firmware build from '%s'; continuing.",
                        identity.software.c_str());
            return true;
        }
        if (*build >= kMinPvs6Build) {
            report_.add(Kind::kOk, "Firmware build %d supports the local API", *build);
            return true;
        }
        report_.add(
            Kind::kFail,
            "Firmware build %d is older than the local API needs (PVS6 build %d). Update the PVS from the SunStrong "
            "Connect app.",
            *build, kMinPvs6Build);
        return false;
    }

    bool accept_serial(const Identity& identity) {
        if (serial_matches(identity.serial.view(), tools_.serial.view())) return true;
        report_.add(Kind::kFail,
                    "This PVS's serial (%s) does not match the configured serial. Not sending the password to it.",
                    masked_serial(identity.serial.view()).c_str());
        return false;
    }

    PvsResult read(const char* path, ReadingsCollector& collector, void (*clear)(void* readings)) {
        return client_.read(path, collector, clear, &tools_.readings);
    }

    bool log_in() {
        report_.step("Logging in");
        Identity identity;
        ReadingsCollector collector(tools_.readings, identity);
        PvsResult result = client_.login();
        if (result == PvsResult::kOk) result = read(kUptimePath, collector, [](void*) {});
        if (result == PvsResult::kLoginRefused) {
            report_.add(Kind::kFail, "%s. The password is the last 5 characters of the PVS serial.", reason());
            return false;
        }
        if (result != PvsResult::kOk) {
            report_.add(Kind::kFail, "Login problem: %s", reason());
            return false;
        }
        if (client_.found() == 0) {
            report_.add(
                Kind::kFail,
                "logged in, but the PVS did not accept the session. The password is the last 5 characters of the PVS "
                "serial.");
            return false;
        }
        Phrase uptime("unknown");
        if (collector.uptime_s) {
            uptime = phrase("%s hours", shown_number(divide_rounded(*collector.uptime_s, kHourSeconds), 1).text);
        }
        report_.add(Kind::kOk, "Logged in; PVS has been running for %s", uptime.c_str());
        return true;
    }

    bool read_all() {
        Readings& readings = tools_.readings;
        Identity identity;
        ReadingsCollector collector(readings, identity);
        readings.clear();
        const struct {
            const char* path;
            void (*clear)(void* readings);
        } kParts[] = {
            {kLivePath, [](void* all) { static_cast<Readings*>(all)->live = {}; }},
            {kMetersPath, [](void* all) { static_cast<Readings*>(all)->meters.count = 0; }},
            {kPanelsPath, [](void* all) { static_cast<Readings*>(all)->panel_count = 0; }},
        };
        for (const auto& part : kParts) {
            if (read(part.path, collector, part.clear) != PvsResult::kOk) {
                report_.add(Kind::kFail, "Reading data failed: %s", reason());
                return false;
            }
        }
        readings.sort_panels();
        return true;
    }

    void show_live() {
        const LiveValues& live = tools_.readings.live;
        report_.step("Right now (whole system)");
        if (live.found == 0) {
            report_.add(Kind::kFail, "No live data returned.");
            return;
        }
        report_.reading("Solar", in_kw(live.solar_kw));
        report_.reading("Home usage", in_kw(live.home_kw));
        report_.reading("Grid", grid_text(live.grid_kw));
        if (live.battery_kw) report_.reading("Battery", in_kw(live.battery_kw));
        if (live.home_kw && *live.home_kw < kNegativeHomeKw) {
            report_.add(Kind::kWarn, "Home usage reads below zero (%s).", in_kw(live.home_kw).c_str());
            report_.add_text(Kind::kNote, kHomeBelowZeroExplanation);
        }
        if (live.time) show_live_time(*live.time);
        report_.add_text(Kind::kNote, "Lifetime totals:");
        report_.reading("Solar Production", in_kwh(live.solar_kwh));
        report_.reading("Home Consumption", in_kwh(live.home_kwh));
        if (live.grid_kwh) {
            report_.reading("Net Grid Usage", phrase("%s (%s)", in_kwh(std::llabs(*live.grid_kwh)).c_str(),
                                                     *live.grid_kwh >= 0 ? "Import" : "Export"));
        }
        if (!live.solar_kw || !live.grid_kw || !live.home_kw) {
            report_.add(Kind::kWarn, "Some live values are missing, so the energy balance could not be checked.");
            return;
        }
        const Micro gap = *live.solar_kw + *live.grid_kw + live.battery_kw.value_or(0) - *live.home_kw;
        if (std::llabs(gap) <= kBalanceToleranceKw) {
            report_.add(Kind::kOk, "Numbers add up (solar + grid = home usage)");
        } else {
            report_.add(Kind::kWarn, "Solar + grid differs from home usage by %s (meter setup may be unusual)",
                        in_kw(gap).c_str());
        }
    }

    void show_live_time(Time time) {
        const Time age = tools_.clock.now() - time;
        const LocalTime local = tools_.zone.local(time);
        report_.reading("Reading time", phrase("%s %02d:%02d:%02d (%s)", to_iso(local.date).c_str(), local.hour,
                                               local.minute, local.second, age_text(age).c_str()));
        if (age > kStaleSeconds) {
            report_.add(Kind::kWarn, "The live reading is %s; the PVS may not be updating it.", age_text(age).c_str());
        }
    }

    void show_meters() {
        report_.step("Meters");
        if (const Meters::Meter* const meter = tools_.readings.meters.production()) {
            report_.add(Kind::kOk, "Production meter %s", or_unknown(meter->serial.view()));
        } else {
            report_.add(Kind::kWarn, "No production meter found.");
        }
        if (const Meters::Meter* const meter = tools_.readings.meters.consumption()) {
            report_.add(Kind::kOk, "Consumption meter %s (home usage and grid can be shown)",
                        or_unknown(meter->serial.view()));
        } else {
            report_.add(Kind::kWarn,
                        "No consumption meter: the dashboard can show solar only, not home usage or grid.");
        }
    }

    void show_panels() {
        const Readings& readings = tools_.readings;
        report_.step("Panels");
        if (readings.panel_count == 0) {
            if (readings.live.solar_kw.value_or(0) > kProducingKw) {
                report_.add(Kind::kFail, "The system is producing but no panels reported. Try again in 5 minutes.");
            } else {
                report_.add(Kind::kWarn, "No panels reporting. This is normal at night; run again in daylight.");
            }
            return;
        }
        std::optional<Time> newest;
        for (int i = 0; i < readings.panel_count; ++i) newest = std::max(newest, readings.panels[i].measured);
        report_.add(Kind::kOk, "%d panels reporting (latest reading %s)", readings.panel_count,
                    minute_text(newest).c_str());
        const Time age = newest ? tools_.clock.now() - *newest : 0;
        if (age > kStaleSeconds) {
            report_.add(
                Kind::kWarn,
                "The panel data is from %s, so it is not current. This is normal after sunset; run again in daylight.",
                age_text(age).c_str());
        }
        write_panels(newest);
        warn_of_older_panels(newest);
    }

    Phrase minute_text(std::optional<Time> time) const {
        if (!time) return Phrase("n/a");
        const LocalTime local = tools_.zone.local(*time);
        return phrase("%s %02d:%02d", to_iso(local.date).c_str(), local.hour, local.minute);
    }

    void write_panels(std::optional<Time> newest) {
        const Readings& readings = tools_.readings;
        Json& json = report_.json();
        json.begin_object().key("kind").string("panels").key("rows").begin_array();
        Micro total = 0;
        for (int i = 0; i < readings.panel_count; ++i) {
            const PanelReading& panel = readings.panels[i];
            total += panel.power_kw.value_or(0);
            json.begin_object().key("number").integer(i + 1);
            json.key("serial").string(or_unknown(panel.serial.view()));
            json.key("watts").watts(panel.power_kw);
            json.key("lifetime_kwh").micro(panel.lifetime_kwh);
            json.key("temp_c");
            if (panel.temp_c10) {
                json.number(*panel.temp_c10, 1);
            } else {
                json.null();
            }
            json.key("last_report").integer(panel.measured);
            json.key("older").boolean(panel.measured != newest);
            json.end_object();
        }
        json.end_array().key("total_w").watts(total).end_object();
    }

    void warn_of_older_panels(std::optional<Time> newest) {
        const Readings& readings = tools_.readings;
        const auto older = [&](const PanelReading& panel) { return panel.measured != newest; };
        const PanelReading* const end = readings.panels + readings.panel_count;
        const auto count = static_cast<int>(std::count_if(readings.panels, end, older));
        if (count == 0) return;
        char text[64 + kMaxPanels * (kSerialBytes + 1)];
        int length = std::snprintf(text, sizeof text, "%d panel(s) have an older reading than the rest", count);
        const char* separator = ": ";
        for (const PanelReading* panel = readings.panels; panel != end; ++panel) {
            if (!older(*panel)) continue;
            length +=
                std::snprintf(text + length, sizeof text - length, "%s%s", separator, or_unknown(panel->serial.view()));
            separator = ", ";
        }
        report_.add_text(Kind::kWarn, text);
    }

    const CheckTools& tools_;
    PvsClient& client_;
    Report& report_;
};

void show_card(const CheckTools& tools, Report& report) {
    CardStatus card;
    {
        const Guard guard(tools.lock);
        card = *tools.card;
    }
    report.step("SD card");
    switch (card.state) {
        case CardState::kStarting: return report.add_text(Kind::kNote, "The board is still looking at the card.");
        case CardState::kSaving:
            return report.add(Kind::kOk, "Every reading is saved on the card. %s GB free",
                              shown_number(static_cast<Micro>(card.free_bytes / 1000), 1).text);
        case CardState::kNoCard:
            return report.add_text(Kind::kWarn, "No card found. Check that it is all the way in and how the reader is "
                                                "connected, and that the pins on the setup page are right.");
        case CardState::kWrongFormat:
            return report.add_text(Kind::kWarn, "The card can't be read. Format it as FAT32 on a computer, which "
                                                "deletes everything on it.");
        case CardState::kFull:
            return report.add_text(Kind::kWarn, "The card is full. Copy its files to a computer and delete old ones.");
        case CardState::kFailing:
            return report.add_text(Kind::kWarn, "The card doesn't take the readings. Check how the reader is connected, "
                                                "or try another card.");
    }
}

void write_logger(const CheckTools& tools, Json& json, Time now) {
    const PollStatus& polls = tools.logger.status();
    const Host& host = tools.logger.host();
    json.begin_object().key("running").boolean(true).key("address");
    if (host.empty()) {
        json.null();
    } else {
        json.string(host.view());
    }
    json.key("failures_in_a_row").integer(polls.failures).key("polls");
    if (polls.last) {
        json.begin_object().key("ts").integer(*polls.last).key("ok").boolean(polls.ok).key("error");
        if (polls.ok) {
            json.null();
        } else {
            json.string(polls.error.view());
        }
        json.key("last_good").integer(polls.last_good).end_object();
    } else {
        json.null();
    }
    std::optional<BelowZero> below_zero;
    {
        const Guard guard(tools.lock);
        below_zero = tools.history.home_below_zero(now - kBelowZeroDays * kDaySeconds);
    }
    json.key("home_below_zero");
    if (below_zero) {
        json.begin_object();
        write_below_zero(json, *below_zero);
        json.key("explanation").string(kHomeBelowZeroExplanation).end_object();
    } else {
        json.null();
    }
    json.end_object();
}

}

void run_check(const CheckTools& tools, Json& json) {
    const uint64_t started_ms = tools.clock.uptime_ms();
    json.begin_object();
    Report report(json);
    const bool finished = Check(tools, report).run();
    if (tools.card) show_card(tools, report);
    report.finish();
    tools.client.use(tools.logger.host(), tools.serial);

    const Time now = tools.clock.now();
    const auto spent_ms = static_cast<int64_t>(tools.clock.uptime_ms() - started_ms);
    json.key("ran_at").integer(now);
    json.key("seconds").number(python_round(spent_ms, 3, 1), 1);
    json.key("practice").boolean(false);
    json.key("failures").integer(report.failures());
    json.key("warnings").integer(report.warnings());
    json.key("finished").boolean(finished);
    json.key("tips").begin_array();
    if (report.failures() > 0) {
        for (const char* tip : kTips) json.string(tip);
    }
    json.end_array().key("logger");
    write_logger(tools, json, now);
    json.end_object();
}

}
