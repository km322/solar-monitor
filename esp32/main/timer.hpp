#pragma once

#include "esp_timer.h"

/// A timer that calls back on the timer task and leaves out what it is late for. It isn't started yet.
esp_timer_handle_t make_timer(const char* name, void (*callback)(void*));
