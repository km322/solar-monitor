#pragma once

#include <vector>

#include "solar/history.hpp"

/// Answers with what the test puts into its members.
class FakeHistory final : public solar::HistoryReader {
   public:
    std::optional<solar::StoredReading> reading;
    std::optional<solar::Time> first;
    std::vector<solar::PanelInfo> panels;
    std::vector<solar::DayRecord> days;
    std::vector<solar::ReadingRecord> readings;
    std::optional<solar::Time> gone_before;
    solar::Energy hourly;
    solar::PanelDay panel_today;
    std::optional<solar::Time> producing;
    std::optional<solar::BelowZero> below_zero;
    /// What home_below_zero() was asked for.
    mutable solar::Time below_zero_since = 0;

    std::optional<solar::StoredReading> latest() const override { return reading; }
    std::optional<solar::Time> first_day() const override { return first; }
    bool has_grid() const override { return true; }
    solar::Energy energy(solar::Time from, solar::Time to) const override {
        solar::Energy sum = hourly;
        for (auto* part : {&sum.solar, &sum.home, &sum.grid}) {
            if (*part) **part *= (to - from) / 3600;
        }
        return sum;
    }
    solar::Peaks peaks(solar::Time, solar::Time) const override { return {hourly.home, hourly.home}; }
    bool site_read_on(solar::Time) const override { return true; }
    std::optional<solar::BelowZero> home_below_zero(solar::Time since) const override {
        below_zero_since = since;
        return below_zero;
    }
    std::optional<solar::Time> producing_since(solar::Time) const override { return producing; }
    int panel_count() const override { return static_cast<int>(panels.size()); }
    solar::PanelInfo panel(int index) const override { return panels[index]; }
    solar::PanelDay panel_day(uint8_t, solar::Time) const override { return panel_today; }
    solar::PanelPeaks panel_peaks(solar::Time) const override { return {}; }
    void visit_readings(solar::Time, const solar::ReadingVisitor& visitor) const override {
        for (const solar::ReadingRecord& each : readings) {
            if (!visitor.on_reading(each)) return;
        }
    }
    std::optional<solar::Time> readings_gone_before() const override { return gone_before; }
    const solar::DayRecord* next_day(solar::Time& after) const override {
        for (const solar::DayRecord& day : days) {
            if (day.totals.start > after) {
                after = day.totals.start;
                return &day;
            }
        }
        return nullptr;
    }
};
