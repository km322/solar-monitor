#include "sdkconfig.h"

#if CONFIG_SM_NETWORK_WIFI

#include <algorithm>
#include <cstring>

#include "esp_log.h"
#include "esp_netif.h"
#include "esp_wifi.h"
#include "net.hpp"
#include "net_common.hpp"
#include "timer.hpp"

namespace net {
namespace {

constexpr char kTag[] = "wifi";
constexpr uint64_t kRejoinDelayUs = 5'000'000;
esp_timer_handle_t g_rejoin = nullptr;

void on_station_event(void*, esp_event_base_t, int32_t id, void* data) {
    if (id == WIFI_EVENT_STA_START) {
        esp_wifi_connect();
    } else if (id == WIFI_EVENT_STA_DISCONNECTED) {
        const auto* event = static_cast<wifi_event_sta_disconnected_t*>(data);
        ESP_LOGW(kTag, "not connected (reason %d), trying again", event->reason);
        set_offline();
        esp_timer_stop(g_rejoin);
        esp_timer_start_once(g_rejoin, kRejoinDelayUs);
    }
}

template <size_t N>
void copy_field(uint8_t (&field)[N], const char* text) {
    std::memcpy(field, text, std::min(std::strlen(text), N));
}

void start_driver() {
    start_common();
    wifi_init_config_t init = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&init));
    ESP_ERROR_CHECK(esp_wifi_set_storage(WIFI_STORAGE_RAM));
}

}

void start_station(const char* wifi_name, const char* password) {
    start_driver();
    g_rejoin = make_timer("rejoin", [](void*) { esp_wifi_connect(); });
    ESP_ERROR_CHECK(esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, &on_station_event, nullptr));
    esp_netif_t* netif = esp_netif_create_default_wifi_sta();
    esp_netif_set_hostname(netif, kHostName);

    wifi_config_t config = {};
    copy_field(config.sta.ssid, wifi_name);
    copy_field(config.sta.password, password);
    config.sta.scan_method = WIFI_ALL_CHANNEL_SCAN;
    config.sta.sort_method = WIFI_CONNECT_AP_BY_SIGNAL;
    config.sta.sae_pwe_h2e = WPA3_SAE_PWE_BOTH;
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &config));
    ESP_ERROR_CHECK(esp_wifi_start());
    ESP_ERROR_CHECK(esp_wifi_set_ps(WIFI_PS_NONE));
}

int find_networks(solar::Text<33>* names, int max) {
    start_driver();
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_start());
    int count = 0;
    if (esp_wifi_scan_start(nullptr, true) == ESP_OK) {
        wifi_ap_record_t record;
        while (count < max && esp_wifi_scan_get_ap_record(&record) == ESP_OK) {
            const solar::Text<33> name(reinterpret_cast<const char*>(record.ssid));
            if (!name.empty() && std::find(names, names + count, name) == names + count) names[count++] = name;
        }
        esp_wifi_clear_ap_list();
    }
    ESP_ERROR_CHECK(esp_wifi_stop());
    return count;
}

void start_setup_network(const char* wifi_name, const char* password) {
    esp_netif_create_default_wifi_ap();
    wifi_config_t config = {};
    copy_field(config.ap.ssid, wifi_name);
    config.ap.ssid_len = static_cast<uint8_t>(std::min(std::strlen(wifi_name), sizeof config.ap.ssid));
    copy_field(config.ap.password, password);
    config.ap.max_connection = 2;
    config.ap.authmode = WIFI_AUTH_WPA2_WPA3_PSK;
    config.ap.sae_pwe_h2e = WPA3_SAE_PWE_BOTH;
    config.ap.pmf_cfg.capable = true;
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_AP));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_AP, &config));
    ESP_ERROR_CHECK(esp_wifi_start());
}

}

#endif
