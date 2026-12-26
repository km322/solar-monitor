#pragma once

#include "solar/pvs_client.hpp"

namespace pvs {

/// Connects to the PVS. Feeds the calling task's watchdog at every network step, because several slow replies in a row
/// can take longer than that allows.
class Link final : public solar::Transport {
   public:
    solar::Reply get(const solar::Host& host, const char* path, const char* header, uint32_t step_ms,
                     solar::BodySink& body) override;
};

}
