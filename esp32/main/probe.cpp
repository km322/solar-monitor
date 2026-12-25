#include "sdkconfig.h"

#if CONFIG_SM_PROBE

#include <algorithm>
#include <atomic>

#include "esp_heap_caps.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "probe.hpp"
#include "timer.hpp"
#include "watch.hpp"

namespace probe {
namespace {

constexpr uint64_t kSampleEveryUs = 1'000;
constexpr int kMaxTasks = 24;

std::atomic<size_t> g_lowest_free = SIZE_MAX;
std::atomic<size_t> g_lowest_largest = SIZE_MAX;

void sample(void*) {
    const watch::Memory now = watch::memory();
    g_lowest_free = std::min(g_lowest_free.load(), now.free);
    g_lowest_largest = std::min(g_lowest_largest.load(), now.largest_block);
}

}

void start() {
    ESP_ERROR_CHECK(esp_timer_start_periodic(make_timer("probe", sample), kSampleEveryUs));
}

void report(solar::Json& json) {
    const watch::Memory now = watch::memory();
    json.begin_object();
    json.key("uptime_s").integer(esp_timer_get_time() / 1'000'000);
    json.key("free").integer(now.free).key("largest").integer(now.largest_block);
    json.key("lowest_ever").integer(now.lowest_free_ever);
    json.key("failed_allocations").integer(now.failed_allocations);
    json.key("lowest").begin_object().key("free").integer(g_lowest_free.exchange(SIZE_MAX));
    json.key("largest").integer(g_lowest_largest.exchange(SIZE_MAX)).end_object();
    json.key("stack_left").begin_object();
    static TaskStatus_t tasks[kMaxTasks];
    const UBaseType_t count = uxTaskGetSystemState(tasks, kMaxTasks, nullptr);
    for (UBaseType_t i = 0; i < count; ++i) json.key(tasks[i].pcTaskName).integer(tasks[i].usStackHighWaterMark);
    json.end_object().end_object();
}

}

#endif
