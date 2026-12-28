#include "solar/card.hpp"

#include <algorithm>

#include "text.hpp"

namespace solar {

std::optional<CardPins> parse_card_pins(std::string_view text) {
    uint8_t pins[4];
    for (int i = 0; i < 4; ++i) {
        const size_t comma = i < 3 ? text.find(',') : text.size();
        if (comma == text.npos) return std::nullopt;
        const std::optional<int> pin = parse_digits(trimmed(text.substr(0, comma)));
        if (!pin || *pin > 63 || std::find(pins, pins + i, *pin) != pins + i) return std::nullopt;
        pins[i] = static_cast<uint8_t>(*pin);
        if (i < 3) text.remove_prefix(comma + 1);
    }
    return CardPins{pins[0], pins[1], pins[2], pins[3]};
}

const char* to_text(CardState state) {
    constexpr const char* kNames[] = {"starting", "saving", "missing", "format", "full", "failing"};
    return kNames[static_cast<int>(state)];
}

}
