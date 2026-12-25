#pragma once

#include "sdmmc_cmd.h"
#include "solar/card.hpp"
#include "task_lock.hpp"

/// An SD card in a reader on the SPI pins; in the emulator the card of its SD host.
class SdCard final : public solar::Card {
   public:
    explicit SdCard(const solar::CardPins& pins) : pins_(pins) {}

    /// An example of pins that are free on most boards with this chip.
    static const char* usual_pins();
    /// False for pins that this chip doesn't have, or that its flash or the BOOT button uses.
    static bool usable(const solar::CardPins& pins);

    Mount mount() override;
    void unmount() override;
    bool answers() override;
    uint64_t free_bytes() override;
    std::optional<size_t> size(const char* name) override;
    bool read(const char* name, size_t from, solar::Sink& to) override;
    solar::Text<16> first_name(const char* folder) override;
    bool truncate(const char* name, size_t size) override;
    bool rename(const char* from, const char* to) override;
    bool open(const char* name, bool append) override;
    bool write(std::string_view piece) override;
    bool close() override;

   private:
    esp_err_t start_card();

    const solar::CardPins pins_;
    /// Held for each use of the card, so that it is never unmounted while the web server reads from it.
    TaskLock lock_;
    sdmmc_card_t* card_ = nullptr;
    int file_ = -1;
};
