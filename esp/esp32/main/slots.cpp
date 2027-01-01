#include "slots.hpp"

#include "esp_flash_partitions.h"
#include "esp_log.h"
#include "esp_system.h"
#include "esp_task_wdt.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "net.hpp"
#include "sdkconfig.h"
#include "spi_flash_mmap.h"
#include "watch.hpp"
#include "web.hpp"

namespace {

constexpr char kTag[] = "update";
/// The page asks how it goes every 2 seconds.
constexpr uint32_t kRestartDelayMs = 3'000;

esp_ota_img_states_t state_of(const esp_partition_t* partition) {
    esp_ota_img_states_t state = ESP_OTA_IMG_UNDEFINED;
    esp_ota_get_state_partition(partition, &state);
    return state;
}

bool runs_on_trial() { return state_of(esp_ota_get_running_partition()) == ESP_OTA_IMG_PENDING_VERIFY; }

bool new_version_goes_on() {
    static bool proved = false;
    if (proved) return true;
    const solar::Proof proof = solar::judge(esp_timer_get_time() / 1000, web::alive() && net::wait_until_online(0));
    if (proof == solar::Proof::kPassed && esp_ota_mark_app_valid_cancel_rollback() == ESP_OK) {
        proved = true;
        ESP_LOGI(kTag, "the new version works and stays");
    }
    return proof != solar::Proof::kFailed;
}

}

FirmwareSlots::FirmwareSlots() : other_partition_(esp_ota_get_next_update_partition(nullptr)) {
    const void* flash = nullptr;
    spi_flash_mmap_handle_t mapping;
    if (spi_flash_mmap(0, SPI_FLASH_MMU_PAGE_SIZE, SPI_FLASH_MMAP_DATA, &flash, &mapping) == ESP_OK) {
        table_ = {static_cast<const char*>(flash) + CONFIG_PARTITION_TABLE_OFFSET, ESP_PARTITION_TABLE_MAX_LEN};
    }
    if (esp_ota_get_partition_description(other_partition_, &other_) != ESP_OK) other_ = {};
    const esp_ota_img_states_t state = state_of(other_partition_);
    other_failed_ = state == ESP_OTA_IMG_ABORTED || state == ESP_OTA_IMG_INVALID;
}

bool FirmwareSlots::begin() {
    return !table_.empty() && esp_ota_begin(other_partition_, OTA_WITH_SEQUENTIAL_WRITES, &writing_) == ESP_OK;
}

bool FirmwareSlots::write(std::string_view piece) {
    esp_task_wdt_reset();
    return esp_ota_write(writing_, piece.data(), piece.size()) == ESP_OK;
}

bool FirmwareSlots::finish() {
    esp_task_wdt_reset();
    return esp_ota_end(writing_) == ESP_OK && esp_ota_set_boot_partition(other_partition_) == ESP_OK;
}

void FirmwareSlots::abort() { esp_ota_abort(writing_); }

void FirmwareSlots::restart() {
    ESP_LOGI(kTag, "restarting with the new version");
    vTaskDelay(pdMS_TO_TICKS(kRestartDelayMs));
    esp_restart();
}

bool FirmwareSlots::on_trial() const { return runs_on_trial(); }

void watch_new_version() {
    if (!runs_on_trial()) return;
    ESP_LOGI(kTag, "this version is new and has to prove itself");
    watch::require("the new version does not work", new_version_goes_on, 1);
}
