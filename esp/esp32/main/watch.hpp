#pragma once

#include <cstddef>
#include <cstdint>

/// Restarts the board when it can't go on by itself, since nobody is there to do it.
namespace watch {

struct Memory {
    size_t free;
    size_t largest_block;
    size_t lowest_free_ever;
    uint32_t failed_allocations;
};
Memory memory();

/// Logs the memory every 10 minutes, and restarts when no TLS record would fit in it for 5 minutes.
void start();

/// Restarts the board once `healthy` has answered false for `seconds` in a row. It is asked every
/// 30 seconds on the timer task, so it must return at once. At most 4 of these.
void require(const char* what, bool (*healthy)(), uint32_t seconds);

}
