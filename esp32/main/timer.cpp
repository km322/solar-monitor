#include "timer.hpp"

#include "esp_err.h"

esp_timer_handle_t make_timer(const char* name, void (*callback)(void*)) {
    const esp_timer_create_args_t args = {
        .callback = callback,
        .arg = nullptr,
        .dispatch_method = ESP_TIMER_TASK,
        .name = name,
        .skip_unhandled_events = true,
    };
    esp_timer_handle_t timer = nullptr;
    ESP_ERROR_CHECK(esp_timer_create(&args, &timer));
    return timer;
}
