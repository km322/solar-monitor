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
solar::Updater* g_updater = nullptr;
solar::PgeSync* g_pge = nullptr;
TaskHandle_t g_task = nullptr;
std::atomic<httpd_req_t*> g_request = nullptr;
solar::Dashboard::Next g_what = solar::Dashboard::Next::kDone;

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

void answer(httpd_req_t* request) {
    if (g_what == solar::Dashboard::Next::kFindUpdate) {
        g_updater->check();
        web::answer_check(request, [](solar::Json& json) { g_updater->write_status(json); });
    } else {
        web::answer_check(request, [](solar::Json& json) { solar::run_check(*g_tools, json); });
    }
}

void run(void*) {
    esp_task_wdt_add(nullptr);
    net::wait_until_online(kFirstWaitMs);
    while (true) {
        esp_task_wdt_reset();
        if (httpd_req_t* const request = g_request) {
            answer(request);
            g_request = nullptr;
        }
        if (g_updater->is_running()) {
            if (g_pge) g_pge->cancel();
            g_updater->run();
        }
        const uint32_t pause_ms = g_worker->step();
        log_new_poll();
        ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(pause_ms));
    }
}

}

void start(solar::PvsWorker& worker, const solar::CheckTools& tools, solar::Updater& updater, solar::PgeSync* pge) {
    g_worker = &worker;
    g_tools = &tools;
    g_updater = &updater;
    g_pge = pge;
    xTaskCreate(run, "pvs", kStackBytes, nullptr, kPriority, &g_task);
    watch::require("no poll was started", [] { return !g_worker->stuck(g_tools->clock.uptime_ms()); }, 1);
}

bool check(httpd_req_t* request, solar::Dashboard::Next what) {
    if (g_request) return false;
    g_what = what;
    g_request = request;
    xTaskNotifyGive(g_task);
    return true;
}

}
