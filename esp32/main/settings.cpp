#include "settings.hpp"

#include "esp_log.h"
#include "esp_random.h"
#include "nvs_flash.h"

namespace settings {
namespace {

constexpr char kTag[] = "settings";
constexpr char kNamespace[] = "setup";
constexpr char kSecret[] = "secret";

template <typename Settings, typename Visit>
void for_each_field(Settings& settings, Visit visit) {
    visit("wifi_name", settings.wifi_name);
    visit("wifi_password", settings.wifi_password);
    visit("serial", settings.serial);
    visit("pvs_address", settings.pvs_address);
    visit("site_name", settings.site_name);
    visit("zone", settings.zone);
    visit("username", settings.username);
    visit("password", settings.password);
}

esp_err_t write(const solar::Settings& settings) {
    nvs_handle_t handle;
    esp_err_t error = nvs_open(kNamespace, NVS_READWRITE, &handle);
    if (error != ESP_OK) return error;
    const auto keep_first = [&](esp_err_t result) {
        if (error == ESP_OK) error = result;
    };
    for_each_field(settings,
                   [&](const char* key, const auto& text) { keep_first(nvs_set_str(handle, key, text.c_str())); });
    solar::Digest secret;
    esp_fill_random(secret, sizeof secret);
    keep_first(nvs_set_blob(handle, kSecret, secret, sizeof secret));
    keep_first(nvs_commit(handle));
    nvs_close(handle);
    return error;
}

}

solar::Settings load() {
    solar::Settings settings;
    nvs_handle_t handle;
    if (nvs_open(kNamespace, NVS_READONLY, &handle) != ESP_OK) return settings;
    for_each_field(settings, [&](const char* key, auto& text) {
        char value[sizeof text];
        size_t length = sizeof value;
        if (nvs_get_str(handle, key, value, &length) == ESP_OK) text.assign(value);
    });
    nvs_close(handle);
    return settings;
}

void load_secret(solar::Digest& secret) {
    nvs_handle_t handle;
    size_t length = sizeof secret;
    esp_err_t error = nvs_open(kNamespace, NVS_READONLY, &handle);
    if (error == ESP_OK) {
        error = nvs_get_blob(handle, kSecret, secret, &length);
        nvs_close(handle);
    }
    if (error != ESP_OK || length != sizeof secret) esp_fill_random(secret, sizeof secret);
}

bool save(const solar::Settings& settings) {
    esp_err_t error = write(settings);
    if (error != ESP_OK) {
        ESP_LOGW(kTag, "cannot save: %s; erasing the old settings first", esp_err_to_name(error));
        nvs_flash_deinit();
        nvs_flash_erase();
        nvs_flash_init();
        error = write(settings);
    }
    if (error != ESP_OK) ESP_LOGE(kTag, "cannot save: %s", esp_err_to_name(error));
    return error == ESP_OK;
}

}
