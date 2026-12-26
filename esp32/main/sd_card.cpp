#include "sd_card.hpp"

#include <dirent.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

#include <cctype>
#include <cerrno>
#include <cstdio>

#include "driver/gpio.h"
#include "esp_log.h"
#include "esp_private/esp_gpio_reserve.h"
#include "esp_vfs_fat.h"
#include "sdkconfig.h"
#include "setup_mode.hpp"
#if CONFIG_SM_NETWORK_QEMU && SOC_SDMMC_HOST_SUPPORTED
#define SM_EMULATED_CARD 1
#include "driver/sdmmc_host.h"
#else
#include "driver/sdspi_host.h"
#include "driver/spi_common.h"
#endif

namespace {

constexpr char kTag[] = "card";
constexpr char kRoot[] = "/sd";
constexpr size_t kPieceBytes = 512;
/// Well below the 20 MHz that cards can do, because jumper wires carry it safely.
constexpr int kSpeedKhz = 4'000;

/// Where a file is in the board's file system.
class Path {
   public:
    explicit Path(const char* name) { std::snprintf(text_, sizeof text_, "%s/solar/%s", kRoot, name); }
    operator const char*() const { return text_; }

    void make_folders() {
        for (char* c = text_ + sizeof kRoot; *c; ++c) {
            if (*c != '/') continue;
            *c = '\0';
            mkdir(text_, 0777);
            *c = '/';
        }
    }

   private:
    char text_[64];
};

}

const char* SdCard::usual_pins() {
#if CONFIG_IDF_TARGET_ESP32
    return "5, 18, 23, 19";
#elif CONFIG_IDF_TARGET_ESP32S3
    return "10, 12, 11, 13";
#elif CONFIG_IDF_TARGET_ESP32C3
    return "7, 4, 6, 5";
#else
    return "18, 19, 20, 21";
#endif
}

bool SdCard::usable(const solar::CardPins& pins) {
    for (int pin : {pins.cs, pins.sck, pins.mosi, pins.miso}) {
        const bool exists = pin == pins.miso ? GPIO_IS_VALID_GPIO(pin) : GPIO_IS_VALID_OUTPUT_GPIO(pin);
        if (!exists || pin == setup_mode::kBootButton || esp_gpio_is_reserved(BIT64(pin))) return false;
    }
    return true;
}

SdCard::Mount SdCard::mount() {
    const solar::Guard guard(lock_);
    const esp_err_t error = start_card();
    if (error == ESP_OK) return Mount::kReady;
    card_ = nullptr;
    ESP_LOGW(kTag, "cannot use the card: %s", esp_err_to_name(error));
    return error == ESP_FAIL ? Mount::kWrongFormat : Mount::kNoCard;
}

esp_err_t SdCard::start_card() {
    esp_vfs_fat_mount_config_t config = VFS_FAT_MOUNT_DEFAULT_CONFIG();
    config.max_files = 2;
#if SM_EMULATED_CARD
    sdmmc_host_t host = SDMMC_HOST_DEFAULT();
    host.flags = SDMMC_HOST_FLAG_1BIT;
    sdmmc_slot_config_t slot = SDMMC_SLOT_CONFIG_DEFAULT();
    slot.width = 1;
    return esp_vfs_fat_sdmmc_mount(kRoot, &host, &slot, &config, &card_);
#else
    sdmmc_host_t host = SDSPI_HOST_DEFAULT();
    host.max_freq_khz = kSpeedKhz;
    spi_bus_config_t bus = {};
    bus.mosi_io_num = pins_.mosi;
    bus.miso_io_num = pins_.miso;
    bus.sclk_io_num = pins_.sck;
    bus.quadwp_io_num = bus.quadhd_io_num = -1;
    const auto spi = static_cast<spi_host_device_t>(host.slot);
    const esp_err_t error = spi_bus_initialize(spi, &bus, SDSPI_DEFAULT_DMA);
    if (error != ESP_OK && error != ESP_ERR_INVALID_STATE) return error;
    gpio_pullup_en(static_cast<gpio_num_t>(pins_.miso));
    sdspi_device_config_t device = SDSPI_DEVICE_CONFIG_DEFAULT();
    device.host_id = spi;
    device.gpio_cs = static_cast<gpio_num_t>(pins_.cs);
    return esp_vfs_fat_sdspi_mount(kRoot, &host, &device, &config, &card_);
#endif
}

void SdCard::unmount() {
    const solar::Guard guard(lock_);
    if (card_) esp_vfs_fat_sdcard_unmount(kRoot, card_);
    card_ = nullptr;
}

bool SdCard::answers() {
    const solar::Guard guard(lock_);
    return card_ && sdmmc_get_status(card_) == ESP_OK;
}

uint64_t SdCard::free_bytes() {
    const solar::Guard guard(lock_);
    uint64_t total = 0, free = 0;
    return card_ && esp_vfs_fat_info(kRoot, &total, &free) == ESP_OK ? free : 0;
}

std::optional<size_t> SdCard::size(const char* name) {
    const solar::Guard guard(lock_);
    struct stat found = {};
    if (!card_ || stat(Path(name), &found) != 0) return std::nullopt;
    return found.st_size;
}

bool SdCard::read(const char* name, size_t from, solar::Sink& to) {
    const solar::Guard guard(lock_);
    const int file = card_ ? ::open(Path(name), O_RDONLY) : -1;
    if (file < 0) return false;
    char piece[kPieceBytes];
    ssize_t got = lseek(file, static_cast<off_t>(from), SEEK_SET) < 0 ? -1 : 1;
    while (got > 0) {
        got = ::read(file, piece, sizeof piece);
        if (got > 0 && !to.write({piece, static_cast<size_t>(got)})) got = -1;
    }
    ::close(file);
    return got == 0;
}

solar::Text<16> SdCard::first_name(const char* folder) {
    const solar::Guard guard(lock_);
    solar::Text<16> first;
    DIR* const entries = card_ ? opendir(Path(folder)) : nullptr;
    if (!entries) return first;
    while (const dirent* const entry = readdir(entries)) {
        const std::string_view name(entry->d_name);
        if (std::isdigit(static_cast<unsigned char>(name[0])) && (first.empty() || name < first.view())) {
            first.assign(name);
        }
    }
    closedir(entries);
    return first;
}

bool SdCard::truncate(const char* name, size_t size) {
    const solar::Guard guard(lock_);
    return card_ && ::truncate(Path(name), static_cast<off_t>(size)) == 0;
}

bool SdCard::rename(const char* from, const char* to) {
    const solar::Guard guard(lock_);
    if (!card_) return false;
    Path target(to);
    target.make_folders();
    unlink(target);
    return ::rename(Path(from), target) == 0;
}

bool SdCard::open(const char* name, bool append) {
    const solar::Guard guard(lock_);
    if (!card_) return false;
    Path path(name);
    path.make_folders();
    file_ = ::open(path, O_WRONLY | O_CREAT | (append ? O_APPEND : O_TRUNC), 0666);
    return file_ >= 0;
}

bool SdCard::write(std::string_view piece) {
    const solar::Guard guard(lock_);
    return ::write(file_, piece.data(), piece.size()) == static_cast<ssize_t>(piece.size());
}

bool SdCard::close() {
    const solar::Guard guard(lock_);
    const bool synced = fsync(file_) == 0;
    const bool closed = ::close(file_) == 0;
    file_ = -1;
    return synced && closed;
}
