#include "solar/card.hpp"

#include "pins.hpp"

namespace solar {

std::optional<CardPins> parse_card_pins(std::string_view text) {
    uint8_t pins[4];
    if (!parse_pins(text, pins)) return std::nullopt;
    return CardPins{pins[0], pins[1], pins[2], pins[3]};
}

const char* to_text(CardState state) {
    constexpr const char* kNames[] = {"starting", "saving", "missing", "format", "full", "failing"};
    return kNames[static_cast<int>(state)];
}

}
