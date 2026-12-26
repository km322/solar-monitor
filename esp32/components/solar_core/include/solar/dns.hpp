#pragma once

#include "solar/types.hpp"

namespace solar {

/// Turns the DNS question in `packet` into its answer: every name is at the IPv4 address `address`. The answer's
/// length; 0 if the packet is no question or the answer needs more than `room`.
size_t answer_dns(uint8_t* packet, size_t length, size_t room, uint32_t address);

}
