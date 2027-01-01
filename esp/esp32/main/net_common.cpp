#include "net_common.hpp"

#include <sys/socket.h>

#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "mdns.h"
#include "net.hpp"

namespace net {
namespace {

constexpr EventBits_t kOnline = BIT0;
EventGroupHandle_t g_state = nullptr;

void on_ip_event(void*, esp_event_base_t, int32_t id, void* data) {
    if (id == IP_EVENT_STA_GOT_IP || id == IP_EVENT_ETH_GOT_IP) {
        const auto* event = static_cast<ip_event_got_ip_t*>(data);
        ESP_LOGI("net", "address " IPSTR, IP2STR(&event->ip_info.ip));
        xEventGroupSetBits(g_state, kOnline);
    } else if (id == IP_EVENT_STA_LOST_IP || id == IP_EVENT_ETH_LOST_IP) {
        set_offline();
    }
}

}

void start_common() {
    g_state = xEventGroupCreate();
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT, ESP_EVENT_ANY_ID, &on_ip_event, nullptr));
    ESP_ERROR_CHECK(mdns_init());
    ESP_ERROR_CHECK(mdns_hostname_set(kHostName));
}

void set_offline() { xEventGroupClearBits(g_state, kOnline); }

bool is_connected(int socket) {
    int error = 0;
    socklen_t length = sizeof error;
    return getsockopt(socket, SOL_SOCKET, SO_ERROR, &error, &length) == 0 && error == 0;
}

bool wait_until_online(uint32_t ms) {
    return xEventGroupWaitBits(g_state, kOnline, pdFALSE, pdTRUE, pdMS_TO_TICKS(ms)) & kOnline;
}

solar::Text<16> address() {
    esp_netif_ip_info_t info = {};
    char text[16] = "";
    if (wait_until_online(0) && esp_netif_get_ip_info(esp_netif_get_default_netif(), &info) == ESP_OK) {
        esp_ip4addr_ntoa(&info.ip, text, sizeof text);
    }
    return solar::Text<16>(text);
}

}
