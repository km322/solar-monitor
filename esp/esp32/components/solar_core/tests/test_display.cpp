#include "solar/display.hpp"

#include <algorithm>
#include <string>
#include <vector>

#include "expect.hpp"

using namespace solar;

namespace {

/// A display's controller that remembers what it was told.
class FakeWire final : public DisplayWire {
   public:
    struct Sent {
        uint8_t command;
        std::vector<uint8_t> values;
        uint32_t waited;
    };
    std::vector<Sent> sent;

    void send(uint8_t command, const uint8_t* values, size_t count) override {
        sent.push_back({command, std::vector<uint8_t>(values, values + count), 0});
    }
    void wait(uint32_t ms) override { sent.back().waited += ms; }

    const Sent& last(uint8_t command) const {
        EXPECT(got(command));
        return *std::find_if(sent.rbegin(), sent.rend(), [&](const Sent& one) { return one.command == command; });
    }
    bool got(uint8_t command) const {
        return std::any_of(sent.begin(), sent.end(), [&](const Sent& one) { return one.command == command; });
    }
};

FakeWire started(const char* name, bool inverted = false, bool swapped = false) {
    const Display* const display = Display::find(name);
    EXPECT(display);
    FakeWire wire;
    start_display({display, display->pins, display->inverted != inverted, swapped}, wire);
    return wire;
}

void test_pins() {
    const auto pins = parse_display_pins("15, 14,13, 2, -, 21");
    EXPECT(pins && pins->cs == 15 && pins->sck == 14 && pins->mosi == 13 && pins->dc == 2);
    EXPECT(pins->reset == kNoPin && pins->light == 21);
    EXPECT(parse_display_pins("15,14,13,2,-,-"));
    for (const char* wrong : {"", "15", "15,14,13,2,-", "15,14,13,2,-,21,", "15,14,13,2,-,21,4", "-,14,13,2,4,21",
                              "15,14,13,2,-,64", "15,14,13,2,-,255", "15,14,13,2,-,15", "a,b,c,d,e,f"}) {
        EXPECT(!parse_display_pins(wrong));
    }
}

/// Nobody has every board, so this finds the slips in the table that no board is needed for.
void test_the_table() {
    for (int i = 0; i < Display::count(); ++i) {
        const Display& display = Display::at(i);
        EXPECT(Display::find(display.name) == &display);
        EXPECT(display.width >= display.height && display.width % 2 == 0 && display.width <= kMaxDisplayWidth);
        EXPECT(display.left + display.width <= 320 && display.top + display.height <= 240);
        EXPECT((display.pins.cs == kNoPin) == (display.chip == Chip::kAny));
        if (display.pins.cs == kNoPin) continue;
        const auto& [cs, sck, mosi, dc, reset, light] = display.pins;
        std::string typed;
        for (int pin : {cs, sck, mosi, dc, reset, light}) {
            typed += (typed.empty() ? "" : ",") + (pin == kNoPin ? "-" : std::to_string(pin));
        }
        EXPECT(parse_display_pins(typed));
    }
    EXPECT(!Display::find("") && !Display::find("nonsense"));
}

void test_the_start() {
    for (int i = 0; i < Display::count(); ++i) {
        const Display& display = Display::at(i);
        const FakeWire wire = started(display.name);
        EXPECT(wire.sent.front().command == 0x01 && wire.sent.front().waited >= 120);
        EXPECT(wire.last(0x11).waited >= 120);
        EXPECT(wire.last(0x3A).values == std::vector<uint8_t>{0x55});
        EXPECT(wire.sent.back().command == 0x29);
        EXPECT(wire.got(display.inverted ? 0x21 : 0x20) && !wire.got(display.inverted ? 0x20 : 0x21));
        const bool is_ili9341 = display.controller == Display::Controller::kIli9341;
        EXPECT(wire.last(0x36).values[0] == (is_ili9341 ? 0x28 : 0x60));
        for (uint8_t only_ili9341 : {0xC0, 0xC1, 0xC5, 0xC7, 0xB1, 0xB6, 0xE0, 0xE1, 0xF2}) {
            EXPECT(wire.got(only_ili9341) == is_ili9341);
        }
    }
}

void test_corrected_colors() {
    EXPECT(started("cyd", false, true).last(0x36).values[0] == 0x20);
    EXPECT(started("cyd-2usb", false, true).last(0x36).values[0] == 0x68);
    EXPECT(started("cyd", true).got(0x21) && !started("cyd", true).got(0x20));
    EXPECT(started("t-display", true).got(0x20) && !started("t-display", true).got(0x21));
}

/// The makers give the place of the glass with the display held upright, where an ST7789 counts the lines of a picture
/// that is wider than high backwards as columns.
void test_the_picture_lands_on_the_glass() {
    struct Glass {
        const char* name;
        int first_column, columns, first_row, rows;
    };
    for (const Glass& glass : {Glass{"cyd-2usb", 0, 240, 0, 320}, Glass{"t-display", 52, 135, 40, 240},
                               Glass{"s3-lcd-1.47", 34, 172, 0, 320}, Glass{"c6-lcd-1.47", 34, 172, 0, 320}}) {
        const FakeWire wire = started(glass.name);
        const auto range = [&](uint8_t command) {
            const std::vector<uint8_t>& values = wire.last(command).values;
            return std::pair(values[0] << 8 | values[1], values[2] << 8 | values[3]);
        };
        const auto [left, right] = range(0x2A);
        const auto [top, bottom] = range(0x2B);
        EXPECT(left == glass.first_row && right == glass.first_row + glass.rows - 1);
        EXPECT(239 - bottom == glass.first_column && 239 - top == glass.first_column + glass.columns - 1);
    }
}

}

int main() {
    test_pins();
    test_the_table();
    test_the_start();
    test_corrected_colors();
    test_the_picture_lands_on_the_glass();
}
