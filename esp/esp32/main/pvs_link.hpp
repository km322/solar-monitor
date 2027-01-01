#pragma once

#include "solar/pvs_client.hpp"

namespace pvs {

/// Connects to the PVS. Its certificate vouches for nothing, so it is not checked.
class Link final : public solar::Transport {
   public:
    solar::Reply get(const solar::Host& host, const char* path, const char* header, uint32_t step_ms,
                     solar::BodySink& body) override;
};

}
