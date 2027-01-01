#pragma once

#include <optional>

#include "solar/history.hpp"

namespace solar {

inline constexpr int kStaleSiteSeconds = 20 * 60;
inline constexpr int kPanelFreshSeconds = 15 * 60;
inline constexpr int kReplacedSilentSeconds = kDaySeconds;
inline constexpr int kSunriseGraceSeconds = kHourSeconds;
inline constexpr int kOrangeSeconds = 2 * kDaySeconds;
inline constexpr Micro kPeerProducingKw = 10'000;
inline constexpr Micro kPeerTodayKwh = 200'000;
inline constexpr Micro kIdleKw = 1'000;
inline constexpr Micro kNoEnergyKwh = 1'000;

/// Panel numbers from 1: first those that the roof drawing gives, then by when each serial was first seen. The number of
/// a replaced panel passes on to the new one.
class PanelNumbers {
   public:
    explicit PanelNumbers(const HistoryReader& history, std::string_view roof = {});
    /// Panels on the roof.
    int count() const { return count_; }
    /// 0: replaced. `index` as in HistoryReader::panel().
    int number(int index) const { return numbers_[index]; }

   private:
    uint8_t numbers_[kMaxPanels] = {};
    int count_ = 0;
};

/// What the whole system is doing, which each panel is judged against.
struct Fleet {
    Time now = 0;
    /// The newest reading of any panel.
    Time newest = 0;
    bool site_fresh = false;
    bool producing = false;
    std::optional<Time> producing_since;
    /// Their median power is above kPeerProducingKw.
    bool peers_producing = false;
    /// Their median energy today is above kPeerTodayKwh.
    bool peers_made_energy = false;

    bool is_fresh(const PanelInfo& panel) const { return newest - panel.last.measured <= kPanelFreshSeconds; }
};

enum class PanelStatus : uint8_t { kUnknown, kResting, kOrange, kWaking, kGrey, kGreen, kRed };
const char* to_text(PanelStatus status);

PanelStatus panel_status(const PanelInfo& panel, const Fleet& fleet, std::optional<Micro> today_kwh);

}
