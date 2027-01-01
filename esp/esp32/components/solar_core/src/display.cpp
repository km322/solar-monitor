#include "solar/display.hpp"

#include <algorithm>

#include "pins.hpp"

namespace solar {
namespace {

constexpr auto kIli9341 = Display::Controller::kIli9341;
constexpr auto kSt7789 = Display::Controller::kSt7789;
constexpr DisplayPins kCheapYellow = {15, 14, 13, 2, kNoPin, 21};
constexpr DisplayPins kTyped = {kNoPin, kNoPin, kNoPin, kNoPin, kNoPin, kNoPin};

constexpr Display kDisplays[] = {
    {"cyd", "Cheap Yellow Display 2.8\" (ESP32-2432S028R) with one USB socket", Chip::kEsp32, kIli9341, 320, 240, 0, 0,
     false, kCheapYellow},
    {"cyd-2usb", "Cheap Yellow Display 2.8\" with two USB sockets", Chip::kEsp32, kSt7789, 320, 240, 0, 0, false,
     kCheapYellow},
    {"t-display", "LilyGO T-Display 1.14\"", Chip::kEsp32, kSt7789, 240, 135, 40, 53, true, {5, 18, 19, 16, 23, 4}},
    {"s3-lcd-1.47", "Waveshare ESP32-S3-LCD-1.47", Chip::kEsp32S3, kSt7789, 320, 172, 0, 34, true,
     {42, 40, 45, 41, 39, 48}},
    {"c6-lcd-1.47", "Waveshare ESP32-C6-LCD-1.47", Chip::kEsp32C6, kSt7789, 320, 172, 0, 34, true,
     {14, 7, 6, 15, 21, 22}},
    {"ili9341", "Another one: ILI9341, 320 x 240", Chip::kAny, kIli9341, 320, 240, 0, 0, false, kTyped},
    {"st7789", "Another one: ST7789, 320 x 240", Chip::kAny, kSt7789, 320, 240, 0, 0, true, kTyped},
    {"st7789-240", "Another one: ST7789, 240 x 240", Chip::kAny, kSt7789, 240, 240, 0, 0, true, kTyped},
};

/// Commands that both controllers have.
constexpr uint8_t kReset = 0x01, kWakeUp = 0x11, kNotInverted = 0x20, kInverted = 0x21, kShow = 0x29, kColumns = 0x2A,
                  kRows = 0x2B, kScan = 0x36, kPixelFormat = 0x3A;
constexpr uint8_t kRgb565 = 0x55;
/// The bits of kScan: wider than high; from the other side, as the glass of an ST7789 is connected; blue before red, as
/// the glass of an ILI9341 is.
constexpr uint8_t kLandscape = 0x20, kMirrored = 0x40, kBlueFirst = 0x08;
constexpr uint32_t kSettleMs = 130;

struct Command {
    uint8_t code, count, values[15];
};
/// The voltages, timing and gamma curves that every library sends to an ILI9341, whose data sheet leaves open how it
/// starts without them. An ST7789 starts with its own good values and must not get these.
constexpr Command kIli9341Tuning[] = {
    {0xCF, 3, {0x00, 0xC1, 0x30}},
    {0xED, 4, {0x64, 0x03, 0x12, 0x81}},
    {0xE8, 3, {0x85, 0x00, 0x78}},
    {0xCB, 5, {0x39, 0x2C, 0x00, 0x34, 0x02}},
    {0xF7, 1, {0x20}},
    {0xEA, 2, {0x00, 0x00}},
    {0xC0, 1, {0x23}},
    {0xC1, 1, {0x10}},
    {0xC5, 2, {0x3E, 0x28}},
    {0xC7, 1, {0x86}},
    {0xB1, 2, {0x00, 0x18}},
    {0xB6, 3, {0x08, 0x82, 0x27}},
    {0xF2, 1, {0x00}},
    {0x26, 1, {0x01}},
    {0xE0, 15, {0x0F, 0x31, 0x2B, 0x0C, 0x0E, 0x08, 0x4E, 0xF1, 0x37, 0x07, 0x10, 0x03, 0x0E, 0x09, 0x00}},
    {0xE1, 15, {0x00, 0x0E, 0x14, 0x03, 0x11, 0x07, 0x31, 0xC1, 0x48, 0x08, 0x0F, 0x0C, 0x31, 0x36, 0x0F}},
};

void send_range(DisplayWire& wire, uint8_t command, int first, int count) {
    const int last = first + count - 1;
    const uint8_t values[] = {static_cast<uint8_t>(first >> 8), static_cast<uint8_t>(first),
                              static_cast<uint8_t>(last >> 8), static_cast<uint8_t>(last)};
    wire.send(command, values, sizeof values);
}

}

std::optional<DisplayPins> parse_display_pins(std::string_view text) {
    uint8_t pins[6];
    if (!parse_pins(text, pins, 4)) return std::nullopt;
    return DisplayPins{pins[0], pins[1], pins[2], pins[3], pins[4], pins[5]};
}

int Display::count() { return static_cast<int>(std::size(kDisplays)); }
const Display& Display::at(int index) { return kDisplays[index]; }

const Display* Display::find(std::string_view name) {
    const auto* const found =
        std::find_if(std::begin(kDisplays), std::end(kDisplays), [&](const Display& one) { return name == one.name; });
    return found == std::end(kDisplays) ? nullptr : found;
}

void start_display(const ChosenDisplay& chosen, DisplayWire& wire) {
    const Display& display = *chosen.display;
    const bool is_ili9341 = display.controller == kIli9341;
    wire.send(kReset, nullptr, 0);
    wire.wait(kSettleMs);
    if (is_ili9341) {
        for (const Command& command : kIli9341Tuning) wire.send(command.code, command.values, command.count);
    }
    wire.send(kWakeUp, nullptr, 0);
    wire.wait(kSettleMs);
    wire.send(kPixelFormat, &kRgb565, 1);
    const uint8_t scan = (is_ili9341 ? kLandscape | kBlueFirst : kLandscape | kMirrored) ^
                         (chosen.red_and_blue_swapped ? kBlueFirst : 0);
    wire.send(kScan, &scan, 1);
    wire.send(chosen.inverted ? kInverted : kNotInverted, nullptr, 0);
    send_range(wire, kColumns, display.left, display.width);
    send_range(wire, kRows, display.top, display.height);
    wire.send(kShow, nullptr, 0);
}

}
