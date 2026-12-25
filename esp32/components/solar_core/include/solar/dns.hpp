#pragma once

#include "solar/types.hpp"

namespace solar {

/// Turns the DNS question in `packet` into its answer: every name has the IPv4 address `address`. Returns the
/// answer's length, or 0 if the packet is no such question or the answer would be longer than `room`.
size_t answer_dns(uint8_t* packet, size_t length, size_t room, uint32_t address);

}
