#include "pvs_task.hpp"

#include <atomic>

#include "esp_log.h"
#include "esp_task_wdt.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "net.hpp"
#include "watch.hpp"
#include "web.hpp"

namespace pvs_task {
namespace {

constexpr char kTag[] = "pvs";
constexpr uint32_t kStackBytes = 10 * 1024;
constexpr uint32_t kFirstWaitMs = 30'000;
/// Above the web server's, so that a poll does not wait for a long export.
constexpr UBaseType_t kPriority = 6;

solar::PvsWorker* g_worker = nullptr;
const solar::CheckTools* g_tools = nullptr;
TaskHandle_t g_task = nullptr;
std::atomic<httpd_req_t*> g_request = nullptr;

void log_new_poll() {
    static std::optional<solar::Time> last;
    static int failures = 0;
    const solar::PollStatus& status = g_tools->logger.status();
    if (status.last == last && status.failures == failures) return;
    last = status.last;
    failures = status.failures;
    if (status.ok) {
        ESP_LOGI(kTag, "poll ok: %d panels", g_tools->readings.panel_count);
    } else {
        ESP_LOGW(kTag, "poll failed (%d in a row): %s", failures, status.error.c_str());
    }
}

void run(void*) {
    esp_task_wdt_add(nullptr);
    net::wait_until_online(kFirstWaitMs);
    while (true) {
        esp_task_wdt_reset();
        if (httpd_req_t* const request = g_request) {
            web::answer_check(request, [](solar::Json& json) { solar::run_check(*g_tools, json); });
            g_request = nullptr;
        }
        const uint32_t pause_ms = g_worker->step();
        log_new_poll();
        ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(pause_ms));
    }
}

}

void start(solar::PvsWorker& worker, const solar::CheckTools& tools) {
    g_worker = &worker;
    g_tools = &tools;
    xTaskCreate(run, "pvs", kStackBytes, nullptr, kPriority, &g_task);
    watch::require("no poll was started", [] { return !g_worker->stuck(g_tools->clock.uptime_ms()); }, 1);
}

bool check(httpd_req_t* request) {
    httpd_req_t* none = nullptr;
    if (!g_request.compare_exchange_strong(none, request)) return false;
    xTaskNotifyGive(g_task);
    return true;
}

}
