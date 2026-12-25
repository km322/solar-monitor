#pragma once

#include "driver/gpio.h"
#include "sdkconfig.h"
#include "solar/setup.hpp"

namespace setup_mode {

#if CONFIG_IDF_TARGET_ESP32 || CONFIG_IDF_TARGET_ESP32S3
inline constexpr gpio_num_t kBootButton = GPIO_NUM_0;
#else
inline constexpr gpio_num_t kBootButton = GPIO_NUM_9;
#endif

/// Restarts the board into setup mode when BOOT is held for 5 seconds.
void watch_button();

/// Whether that is why the board started. Only the first call knows.
bool wanted();

/// Opens the board's own network with the setup page and a DNS server that sends every name there. Restarts when
/// settings are saved, or after 10 minutes without a request if there are complete ones.
void start(const solar::Settings& settings);

}
