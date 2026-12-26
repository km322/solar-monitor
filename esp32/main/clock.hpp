#pragma once

#include "solar/pvs_client.hpp"

class BoardClock final : public solar::Clock {
   public:
    /// Asks for internet time every hour. Needs the network to be started.
    void start_internet_time();

    solar::Time now() const override;
    bool is_set() const override { return now() >= built(); }
    uint64_t uptime_ms() const override;
    std::optional<uint64_t> internet_age_ms() const override;
    solar::Time built() const override;
    void set(solar::Time time) override;
};
