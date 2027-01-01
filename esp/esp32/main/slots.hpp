#pragma once

#include "esp_app_desc.h"
#include "esp_ota_ops.h"
#include "solar/update.hpp"

/// The two app partitions.
class FirmwareSlots final : public solar::Slots {
   public:
    FirmwareSlots();

    bool begin() override;
    std::string_view table() const override { return table_; }
    bool write(std::string_view piece) override;
    bool finish() override;
    void abort() override;
    void restart() override;
    std::string_view other_version() const override { return other_.version; }
    bool other_failed() const override { return other_failed_; }
    bool on_trial() const override;

   private:
    const esp_partition_t* const other_partition_;
    std::string_view table_;
    esp_app_desc_t other_ = {};
    bool other_failed_ = false;
    esp_ota_handle_t writing_ = 0;
};

/// On the first start after an update, has the new version prove itself. Until then, any restart makes the bootloader go
/// back to the version before it.
void watch_new_version();
