#pragma once

#include "solar/setup.hpp"

namespace setup_mode {

/// Restarts the board into setup mode when BOOT is held for 5 seconds.
void watch_button();

/// Whether that is why the board started. Only the first call knows.
bool wanted();

/// Opens the board's own network with the setup page and a DNS server that sends every name there. Restarts when
/// settings are saved, or after 10 minutes without a request if there are complete ones.
void start(const solar::Settings& settings);

}
