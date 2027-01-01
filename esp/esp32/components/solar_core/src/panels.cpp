#include "solar/panels.hpp"

#include "solar/roof.hpp"

namespace solar {

PanelNumbers::PanelNumbers(const HistoryReader& history, std::string_view roof) {
    const int known = history.panel_count();
    Time newest = 0;
    uint32_t first[kMaxPanels];
    uint32_t last[kMaxPanels];
    for (int i = 0; i < known; ++i) {
        const PanelInfo panel = history.panel(i);
        first[i] = static_cast<uint32_t>(panel.first_seen);
        last[i] = panel.last.measured;
        if (last[i] > newest) newest = last[i];
    }
    bool seen[kMaxPanels] = {};
    uint8_t holders[kMaxPanels];
    uint8_t places[kMaxPanels];
    for (int turn = 0; turn < known; ++turn) {
        int next = -1;
        for (int i = 0; i < known; ++i) {
            if (!seen[i] && (next < 0 || first[i] < first[next])) next = i;
        }
        seen[next] = true;
        int replaced = -1;
        for (int i = 0; i < count_; ++i) {
            const uint32_t silent_since = last[holders[i]];
            if (silent_since < first[next] && newest - silent_since > kReplacedSilentSeconds &&
                (replaced < 0 || silent_since > last[holders[replaced]])) {
                replaced = i;
            }
        }
        if (replaced < 0) replaced = count_++;
        holders[replaced] = static_cast<uint8_t>(next);
        places[next] = static_cast<uint8_t>(replaced);
    }

    const RoofSerials chosen = roof.empty() ? RoofSerials() : roof_numbers(roof);
    int8_t turns[kMaxPanels];
    for (int i = 0; i < known; ++i) turns[i] = static_cast<int8_t>(chosen.find(history.panel(i).serial));
    uint8_t given = 0;
    const auto give_number = [&](int place) {
        uint8_t& number = numbers_[holders[place]];
        if (!number) number = ++given;
    };
    for (int turn = 0; turn < chosen.count; ++turn) {
        for (int i = 0; i < known; ++i) {
            if (turns[i] == turn) give_number(places[i]);
        }
    }
    for (int place = 0; place < count_; ++place) give_number(place);
}

const char* to_text(PanelStatus status) {
    constexpr const char* kNames[] = {"unknown", "resting", "orange", "waking", "grey", "green", "red"};
    return kNames[static_cast<int>(status)];
}

PanelStatus panel_status(const PanelInfo& panel, const Fleet& fleet, std::optional<Micro> today_kwh) {
    if (!fleet.site_fresh) return PanelStatus::kUnknown;
    if (!fleet.producing) return PanelStatus::kResting;
    const bool fresh = fleet.is_fresh(panel);
    if (!fresh && fleet.now - panel.last.measured > kOrangeSeconds) return PanelStatus::kOrange;
    if (fleet.producing_since && fleet.now - *fleet.producing_since < kSunriseGraceSeconds) {
        if (!fresh) return PanelStatus::kWaking;
        return panel.made_energy ? PanelStatus::kGreen : PanelStatus::kRed;
    }
    if (!fresh) return PanelStatus::kGrey;
    const bool idle_now = panel.last.power_kw.value_or(0) <= kIdleKw && fleet.peers_producing;
    const bool idle_today = today_kwh && *today_kwh <= kNoEnergyKwh && fleet.peers_made_energy;
    if (!idle_now && !idle_today) return PanelStatus::kGreen;
    return panel.made_energy ? PanelStatus::kGrey : PanelStatus::kRed;
}

}
