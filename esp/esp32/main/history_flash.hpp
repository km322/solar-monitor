#pragma once

#include "esp_partition.h"
#include "solar/flash.hpp"
#include "spi_flash_mmap.h"

/// The "history" flash partition.
class HistoryFlash final : public solar::Flash {
   public:
    /// Finds the partition and maps it for reading. Without one, size() is 0 and nothing can be stored.
    void open();

    const uint8_t* data() const override { return data_; }
    size_t size() const override { return data_ ? partition_->size : 0; }
    size_t readable() const override { return data_ ? kFormerBytes : 0; }
    bool write(size_t offset, const void* bytes, size_t length) override;
    bool erase_sector(size_t offset) override;

   private:
    /// The length of the partition before there was a second place for the firmware.
    static constexpr size_t kFormerBytes = 0x268000;

    void map();
    /// Maps the partition again in the emulator, whose esp32s3 and esp32c3 show old contents after a write.
    bool finish(esp_err_t result);

    const esp_partition_t* partition_ = nullptr;
    spi_flash_mmap_handle_t mapping_ = 0;
    const uint8_t* data_ = nullptr;
};
