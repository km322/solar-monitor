#pragma once

#include "esp_timer.h"

/// Not started yet. It calls back on the timer task, and skips the calls that it is late for.
esp_timer_handle_t make_timer(const char* name, void (*callback)(void*));
