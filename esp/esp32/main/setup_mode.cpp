#include "setup_mode.hpp"

#include "display.hpp"
#include "esp_attr.h"
#include "esp_log.h"
#include "esp_system.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "lwip/sockets.h"
#include "net.hpp"
#include "sd_card.hpp"
#include "settings.hpp"
#include "solar/dns.hpp"
#include "timer.hpp"
#include "watch.hpp"
#include "web.hpp"

namespace setup_mode {
namespace {

constexpr char kTag[] = "setup";
constexpr char kWifiName[] = "Solar Monitor setup";
constexpr char kWifiPassword[] = "solarpanels";
constexpr char kAddress[] = "http://192.168.4.1";
constexpr uint32_t kDnsAddress = 0xC0A80401;
constexpr uint16_t kDnsPort = 53;
constexpr uint32_t kDnsStackBytes = 3 * 1024;
constexpr int kMaxNetworks = 20;
constexpr uint32_t kIdleSeconds = 10 * 60;
constexpr uint64_t kRestartDelayUs = 3'000'000;

constexpr uint64_t kButtonEveryUs = 100'000;
constexpr int kButtonChecks = 50;

#if CONFIG_IDF_TARGET_ESP32
constexpr solar::Chip kChip = solar::Chip::kEsp32;
#elif CONFIG_IDF_TARGET_ESP32S3
constexpr solar::Chip kChip = solar::Chip::kEsp32S3;
#elif CONFIG_IDF_TARGET_ESP32C3
constexpr solar::Chip kChip = solar::Chip::kEsp32C3;
#else
constexpr solar::Chip kChip = solar::Chip::kEsp32C6;
#endif

constexpr uint32_t kWanted = 0x5E709A1D;
RTC_NOINIT_ATTR uint32_t g_wish;

solar::Text<33> g_networks[kMaxNetworks];

void check_button(void*) {
    static bool released = false;
    static int held = 0;
    if (gpio_get_level(kBootButton)) {
        released = true;
        held = 0;
    } else if (released && ++held == kButtonChecks) {
        ESP_LOGI(kTag, "BOOT was held: restarting into setup mode");
        g_wish = kWanted;
        esp_restart();
    }
}

void serve_dns(void*) {
    static uint8_t packet[512];
    const int server = socket(AF_INET, SOCK_DGRAM, 0);
    sockaddr_in address = {};
    address.sin_family = AF_INET;
    address.sin_port = htons(kDnsPort);
    if (server < 0 || bind(server, reinterpret_cast<sockaddr*>(&address), sizeof address) != 0) {
        ESP_LOGE(kTag, "no DNS server: phones won't open the page by themselves");
        vTaskDelete(nullptr);
    }
    while (true) {
        sockaddr_in client = {};
        socklen_t client_length = sizeof client;
        const int received =
            recvfrom(server, packet, sizeof packet, 0, reinterpret_cast<sockaddr*>(&client), &client_length);
        if (received <= 0) continue;
        const size_t length = solar::answer_dns(packet, received, sizeof packet, kDnsAddress);
        if (length > 0) sendto(server, packet, length, 0, reinterpret_cast<sockaddr*>(&client), client_length);
    }
}

void restart_soon() {
    ESP_LOGI(kTag, "settings saved: restarting");
    ESP_ERROR_CHECK(esp_timer_start_once(make_timer("restart", [](void*) { esp_restart(); }), kRestartDelayUs));
}

}

void watch_button() {
    ESP_ERROR_CHECK(gpio_set_direction(kBootButton, GPIO_MODE_INPUT));
    ESP_ERROR_CHECK(gpio_set_pull_mode(kBootButton, GPIO_PULLUP_ONLY));
    ESP_ERROR_CHECK(esp_timer_start_periodic(make_timer("button", check_button), kButtonEveryUs));
}

bool wanted() {
    const bool result = g_wish == kWanted;
    g_wish = 0;
    return result;
}

void start(const solar::Settings& settings) {
    const int count = net::find_networks(g_networks, kMaxNetworks);
    net::start_setup_network(kWifiName, kWifiPassword);
    xTaskCreate(serve_dns, "dns", kDnsStackBytes, nullptr, 5, nullptr);
    if (settings.complete()) {
        watch::require("nobody uses the setup page", [] { return web::idle_seconds() < kIdleSeconds; }, 1);
    }
    static solar::SetupSite site(settings, {g_networks, count}, kAddress, net::kHomeUrl, SdCard::usual_pins(),
                                 kChip, SdCard::usable, display::usable, settings::save);
    web::start_setup(site, restart_soon);
}

}
