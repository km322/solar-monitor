#include "settings.hpp"

#include <memory>
#include <new>

#include "esp_log.h"
#include "esp_random.h"
#include "nvs_flash.h"

namespace settings {
namespace {

constexpr char kTag[] = "settings";
constexpr char kNamespace[] = "setup";
constexpr char kSecret[] = "secret";
constexpr char kRoof[] = "roof";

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
    visit("card_pins", settings.card_pins);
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

bool is_saved(nvs_handle_t handle, const char* key, std::string_view text) {
    size_t length = 0;
    if (nvs_get_blob(handle, key, nullptr, &length) != ESP_OK || length != text.size()) return false;
    const std::unique_ptr<char[]> old(new (std::nothrow) char[length]);
    return old && nvs_get_blob(handle, key, old.get(), &length) == ESP_OK && text == std::string_view(old.get(), length);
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
        const auto buffer = std::make_unique<char[]>(solar::kMaxRoofBytes);
        RoofFlash roof(buffer.get());
        const std::string_view drawing = roof.load();
        nvs_flash_deinit();
        nvs_flash_erase();
        nvs_flash_init();
        error = write(settings);
        if (error == ESP_OK) roof.save(drawing);
    }
    if (error != ESP_OK) ESP_LOGE(kTag, "cannot save: %s", esp_err_to_name(error));
    return error == ESP_OK;
}

std::string_view RoofFlash::load() {
    nvs_handle_t handle;
    if (nvs_open(kNamespace, NVS_READONLY, &handle) != ESP_OK) return {};
    size_t length = solar::kMaxRoofBytes;
    const esp_err_t error = nvs_get_blob(handle, kRoof, buffer_, &length);
    nvs_close(handle);
    return {buffer_, error == ESP_OK ? length : 0};
}

bool RoofFlash::save(std::string_view text) {
    nvs_handle_t handle;
    esp_err_t error = nvs_open(kNamespace, NVS_READWRITE, &handle);
    if (error == ESP_OK) {
        if (text.empty()) {
            error = nvs_erase_key(handle, kRoof);
        } else if (!is_saved(handle, kRoof, text)) {
            error = nvs_set_blob(handle, kRoof, text.data(), text.size());
        }
        if (error == ESP_ERR_NVS_NOT_FOUND) error = ESP_OK;
        if (error == ESP_OK) error = nvs_commit(handle);
        nvs_close(handle);
    }
    if (error != ESP_OK) ESP_LOGE(kTag, "cannot save the roof drawing: %s", esp_err_to_name(error));
    return error == ESP_OK;
}

}
