#pragma once

#include <cmath>
#include <cstdio>
#include <vector>

#include "solar/pvs.hpp"
#include "solar/timezone.hpp"

struct Poll {
    solar::Time time = 0;
    solar::Readings readings;
};

inline const solar::TimeZone& los_angeles() { return *solar::TimeZone::find("America/Los_Angeles"); }

/// The moment that many real minutes after the local midnight.
inline solar::Time minutes_into(solar::Date date, int minutes) {
    return los_angeles().midnight(date) + minutes * 60;
}

inline solar::Micro micro(double value) { return static_cast<solar::Micro>(std::llround(value * 1e6)); }

/// A house with solar panels: its counters go up from poll to poll.
class MadeHouse {
   public:
    explicit MadeHouse(int panels, double daylight_hours = 11, double panel_kw = 0.33)
        : lifetime_(static_cast<size_t>(panels)), daylight_hours_(daylight_hours), panel_kw_(panel_kw) {
        for (int i = 0; i < panels; ++i) lifetime_[static_cast<size_t>(i)] = 5000 + i * 3.7;
    }

    /// What the PVS says at `time`, 45 s after the panels measured; `seconds` since the poll before.
    Poll poll(solar::Time time, int seconds) {
        const solar::LocalTime local = los_angeles().local(time);
        const double hour = local.hour + local.minute / 60.0;
        const bool day = std::abs(hour - 12.5) < daylight_hours_ / 2;
        const double sun = day ? std::sin(((hour - 12.5) / daylight_hours_ + 0.5) * 3.14159265) : 0;
        const double hours = seconds / 3600.0;
        Poll poll;
        poll.time = time;
        double solar_kw = 0;
        for (size_t i = 0; i < lifetime_.size(); ++i) {
            const double kw = sun * panel_kw_ * (1 - 0.01 * static_cast<double>((i * 7 + local.date.day) % 13));
            lifetime_[i] += kw * hours;
            solar_kw += kw;
            if (kw < 0.002) continue;
            solar::PanelReading& panel = poll.readings.panels[poll.readings.panel_count++];
            char serial[solar::kSerialBytes];
            std::snprintf(serial, sizeof serial, "E%014d", static_cast<int>(i) + 1);
            panel.serial = solar::Serial(serial);
            panel.model = solar::Model("AC_Module_Type_H");
            panel.measured = time - 45;
            panel.lifetime_kwh = micro(lifetime_[i]);
            panel.power_kw = static_cast<int32_t>(micro(kw));
            panel.temp_c10 = static_cast<int16_t>(180 + 250 * sun);
            panel.dc_volts10 = static_cast<uint16_t>(550 + 40 * sun);
        }
        const double home_kw = 0.4 + 0.3 * std::sin(hour) * std::sin(hour) + (hour > 17 && hour < 21 ? 2.2 : 0);
        solar_ += solar_kw * hours;
        home_ += home_kw * hours;
        solar::LiveValues& live = poll.readings.live;
        live.time = time - 3;
        live.solar_kw = micro(solar_kw);
        live.home_kw = micro(home_kw);
        live.grid_kw = micro(home_kw) - micro(solar_kw);
        live.solar_kwh = micro(solar_);
        live.home_kwh = micro(home_);
        live.grid_kwh = micro(home_) - micro(solar_) + 7 * solar::kOne;
        return poll;
    }

    /// One poll after the other from `from` until `to`.
    std::vector<Poll> polls(solar::Time from, solar::Time to, int seconds = 300) {
        std::vector<Poll> all;
        for (solar::Time time = from + 45; time < to; time += seconds) all.push_back(poll(time, seconds));
        return all;
    }

   private:
    std::vector<double> lifetime_;
    double daylight_hours_;
    double panel_kw_;
    double solar_ = 23000;
    double home_ = 31000;
};
