#pragma once

#include "solar/json.hpp"

/// Testing only: reports the board's memory at /probe in QEMU builds.
namespace probe {

void start();

/// "lowest" is since the last report, sampled every millisecond.
void report(solar::Json& json);

}
