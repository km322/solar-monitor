#include "history_flash.hpp"

#include "esp_log.h"
#include "sdkconfig.h"

namespace {
constexpr char kTag[] = "history";
constexpr auto kPartitionType = static_cast<esp_partition_type_t>(0x40);
constexpr auto kPartitionSubtype = static_cast<esp_partition_subtype_t>(0x00);
}

void HistoryFlash::open() {
    partition_ = esp_partition_find_first(kPartitionType, kPartitionSubtype, "history");
    if (partition_) {
        map();
    } else {
        ESP_LOGE(kTag, "no history partition: flash the whole firmware file from address 0");
    }
}

void HistoryFlash::map() {
    const size_t start_in_page = partition_->address % SPI_FLASH_MMU_PAGE_SIZE;
    const void* mapped = nullptr;
    const esp_err_t error = spi_flash_mmap(partition_->address - start_in_page, start_in_page + kFormerBytes,
                                           SPI_FLASH_MMAP_DATA, &mapped, &mapping_);
    if (error != ESP_OK) ESP_LOGE(kTag, "cannot map the history partition: %s", esp_err_to_name(error));
    data_ = error == ESP_OK ? static_cast<const uint8_t*>(mapped) + start_in_page : nullptr;
}

bool HistoryFlash::write(size_t offset, const void* bytes, size_t length) {
    return finish(esp_partition_write(partition_, offset, bytes, length));
}

bool HistoryFlash::erase_sector(size_t offset) {
    return finish(esp_partition_erase_range(partition_, offset, solar::kSectorBytes));
}

bool HistoryFlash::finish(esp_err_t result) {
#if CONFIG_SM_NETWORK_QEMU
    spi_flash_munmap(mapping_);
    map();
#endif
    return result == ESP_OK;
}
