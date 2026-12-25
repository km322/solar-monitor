#pragma once

#include <optional>

#include "solar/json.hpp"
#include "solar/timezone.hpp"

namespace solar {

/// The GPIO numbers that the card reader is connected to.
struct CardPins {
    uint8_t cs, sck, mosi, miso;
};
/// "5, 18, 23, 19": four different numbers in this order; nothing if it isn't that.
std::optional<CardPins> parse_card_pins(std::string_view text);

/// An SD card. Files are named from the card's folder for Solar Monitor on; writing one makes its folder too.
/// One task mounts and writes, any may read.
class Card : public Sink {
   public:
    enum class Mount : uint8_t { kReady, kNoCard, kWrongFormat };
    /// Never formats a card.
    virtual Mount mount() = 0;
    virtual void unmount() = 0;
    /// Asks the card itself: false once it was taken out.
    virtual bool answers() = 0;
    virtual uint64_t free_bytes() = 0;

    /// Nothing: there is no such file, or no card.
    virtual std::optional<size_t> size(const char* name) = 0;
    /// The file from a byte on. False if a part could not be read or was not taken.
    virtual bool read(const char* name, size_t from, Sink& to) = 0;
    /// The first name in a folder, by the alphabet, of those that begin with a digit; empty if there is none.
    virtual Text<16> first_name(const char* folder) = 0;
    virtual bool truncate(const char* name, size_t size) = 0;
    virtual bool rename(const char* from, const char* to) = 0;

    /// Opens the one file that write() adds to: at its end, or as a new one in place of the old.
    virtual bool open(const char* name, bool append) = 0;
    /// True once all of it is safely on the card.
    virtual bool close() = 0;

   protected:
    ~Card() = default;
};

enum class CardState : uint8_t { kStarting, kSaving, kNoCard, kWrongFormat, kFull, kFailing };
const char* to_text(CardState state);

struct CardStatus {
    CardState state = CardState::kStarting;
    uint64_t free_bytes = 0;
    /// The first day whose replay is on the card.
    std::optional<Date> first_replay;
};

}
