#include "card_task.hpp"

#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

namespace card_task {
namespace {

constexpr char kTag[] = "card";
constexpr uint32_t kStackBytes = 6 * 1024;
constexpr UBaseType_t kPriority = 3;
constexpr uint32_t kEveryMs = 10'000;

void run(void* argument) {
    auto& copy = *static_cast<solar::CardCopy*>(argument);
    solar::CardState last = solar::CardState::kStarting;
    while (true) {
        copy.step();
        const solar::CardState state = copy.status().state;
        if (state != last) ESP_LOGI(kTag, "%s", solar::to_text(state));
        last = state;
        vTaskDelay(pdMS_TO_TICKS(kEveryMs));
    }
}

}

void start(solar::CardCopy& copy) { xTaskCreate(run, "card", kStackBytes, &copy, kPriority, nullptr); }

}
