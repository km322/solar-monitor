#pragma once

#include "solar/pvs_client.hpp"

namespace pvs {

/// Connects to the PVS. Only one request may run at a time. Feeds the task watchdog at every network step,
/// because a slow reply can take its whole time.
class Link final : public solar::Transport {
   public:
    solar::Reply get(const solar::Host& host, const char* path, const char* header, uint32_t step_ms,
                     solar::BodySink& body) override;
};

}
