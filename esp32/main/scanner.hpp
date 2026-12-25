#pragma once

#include <cstdint>

#include "solar/pvs_client.hpp"

/// Tries the addresses of the home network, a few at a time.
class HomeScanner final : public solar::Scanner {
   public:
    bool next(bool restart, solar::Host& host) override;

   private:
    static constexpr int kAtOnce = 4;

    bool begin();
    void try_some();

    uint32_t next_ = 0;
    uint32_t end_ = 0;
    uint32_t own_ = 0;
    uint32_t open_[kAtOnce] = {};
    int open_count_ = 0;
};
