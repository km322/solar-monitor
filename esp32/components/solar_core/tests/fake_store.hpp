#pragma once

#include <vector>

#include "solar/logger.hpp"

/// Remembers when readings came and what the last one said.
class FakeStore final : public solar::ReadingStore {
   public:
    Added add(solar::Time polled, const solar::Readings& readings) override {
        EXPECT(lock_.taken == 1);
        if (flash_broken) return Added::kFlashError;
        if (polled <= newest()) return Added::kTooOld;
        times.push_back(polled);
        site = site_reading(readings, polled);
        panel_count = readings.panel_count;
        return Added::kStored;
    }
    solar::Time newest() const override { return times.empty() ? 0 : times.back(); }
    void drop_after(solar::Time now) override {
        EXPECT(lock_.taken == 1);
        while (newest() > now) times.pop_back();
    }
    const solar::Host& pvs_host() const override { return host; }
    void remember_pvs_host(const solar::Host& to) override { host = to; }

    explicit FakeStore(const FakeLock& lock) : lock_(lock) {}

    std::vector<solar::Time> times;
    std::optional<solar::SiteReading> site;
    int panel_count = 0;
    solar::Host host;
    bool flash_broken = false;

   private:
    const FakeLock& lock_;
};
