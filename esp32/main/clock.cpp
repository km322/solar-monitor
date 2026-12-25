#include "clock.hpp"

#include <sys/time.h>

#include <atomic>
#include <ctime>

#include "esp_log.h"
#include "esp_netif_sntp.h"
#include "esp_timer.h"

namespace {

constexpr char kTag[] = "clock";
std::atomic<uint32_t> g_synced_s = 0;

void on_internet_time(timeval*) { g_synced_s = static_cast<uint32_t>(esp_timer_get_time() / 1'000'000); }

}

void BoardClock::start_internet_time() {
    esp_sntp_config_t config = ESP_NETIF_SNTP_DEFAULT_CONFIG("pool.ntp.org");
    config.sync_cb = on_internet_time;
    ESP_ERROR_CHECK(esp_netif_sntp_init(&config));
}

solar::Time BoardClock::now() const { return time(nullptr); }

uint64_t BoardClock::uptime_ms() const { return esp_timer_get_time() / 1000; }

std::optional<uint64_t> BoardClock::internet_age_ms() const {
    const uint64_t synced_ms = g_synced_s * uint64_t{1000};
    if (!synced_ms) return std::nullopt;
    return uptime_ms() - synced_ms;
}

solar::Time BoardClock::built() const { return SM_BUILT_AT; }

void BoardClock::set(solar::Time to) {
    ESP_LOGW(kTag, "no internet time: using the PVS's, %lld s from the board's", to - now());
    const timeval value = {.tv_sec = static_cast<time_t>(to), .tv_usec = 0};
    settimeofday(&value, nullptr);
}
