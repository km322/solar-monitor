#include "watch.hpp"

#include <atomic>
#include <cassert>
#include <iterator>

#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_system.h"
#include "timer.hpp"

namespace watch {
namespace {

constexpr char kTag[] = "watch";
constexpr uint32_t kCaps = MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT;
constexpr uint32_t kCheckEverySeconds = 30;
constexpr int kLogEveryChecks = 20;
constexpr size_t kLowBlockBytes = 20 * 1024;
constexpr uint32_t kLowMemorySeconds = 300;

struct Rule {
    const char* what;
    bool (*healthy)();
    uint32_t checks;
    uint32_t failed;
};
Rule g_rules[4];
std::atomic<size_t> g_rule_count = 0;
std::atomic<uint32_t> g_failed_allocations = 0;

void check(void*) {
    static int checks = 0;
    if (checks++ % kLogEveryChecks == 0) {
        const Memory now = memory();
        ESP_LOGI(kTag, "free %u, largest block %u, lowest ever %u, failed allocations %lu", now.free, now.largest_block,
                 now.lowest_free_ever, now.failed_allocations);
    }
    for (size_t i = 0; i < g_rule_count; ++i) {
        Rule& rule = g_rules[i];
        rule.failed = rule.healthy() ? 0 : rule.failed + 1;
        if (rule.failed >= rule.checks) {
            ESP_LOGE(kTag, "%s: restarting", rule.what);
            esp_restart();
        }
    }
}

}

Memory memory() {
    return {heap_caps_get_free_size(kCaps), heap_caps_get_largest_free_block(kCaps),
            heap_caps_get_minimum_free_size(kCaps), g_failed_allocations};
}

void start() {
    heap_caps_register_failed_alloc_callback(
        [](size_t, uint32_t, const char*) { g_failed_allocations = g_failed_allocations + 1; });
    require(
        "too little memory", [] { return heap_caps_get_largest_free_block(kCaps) >= kLowBlockBytes; },
        kLowMemorySeconds);
    ESP_ERROR_CHECK(esp_timer_start_periodic(make_timer("watch", check), kCheckEverySeconds * 1'000'000));
}

void require(const char* what, bool (*healthy)(), uint32_t seconds) {
    const size_t index = g_rule_count;
    assert(index < std::size(g_rules));
    g_rules[index] = {what, healthy, (seconds + kCheckEverySeconds - 1) / kCheckEverySeconds, 0};
    g_rule_count = index + 1;
}

}
