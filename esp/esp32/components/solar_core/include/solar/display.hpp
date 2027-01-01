#pragma once

#include <cstddef>
#include <cstdint>
#include <optional>
#include <string_view>

namespace solar {

inline constexpr uint8_t kNoPin = 255;

/// The GPIO numbers that the display is connected to. `reset` and `light` can be kNoPin.
struct DisplayPins {
    uint8_t cs, sck, mosi, dc, reset, light;
};
/// From different numbers in this order, with "-" for a reset or light that is not connected: "15, 14, 13, 2, -, 21".
std::optional<DisplayPins> parse_display_pins(std::string_view text);

enum class Chip : uint8_t { kEsp32, kEsp32S3, kEsp32C3, kEsp32C6, kAny };

/// A board with a display, or a display alone, that the setup page offers. It is shown wider than high.
struct Display {
    enum class Controller : uint8_t { kIli9341, kSt7789 };

    /// As it is saved.
    const char* name;
    const char* label;
    Chip chip;
    Controller controller;
    uint16_t width, height;
    /// Where the glass starts in the controller's memory, which is 320 x 240.
    uint8_t left, top;
    /// Whether this glass needs the controller to turn every color into its opposite.
    bool inverted;
    /// `cs` is kNoPin when a person types the pins.
    DisplayPins pins;

    static int count();
    static const Display& at(int index);
    /// Null for a name that is not offered.
    static const Display* find(std::string_view name);
};
/// Of all displays.
inline constexpr int kMaxDisplayWidth = 320;

/// The display that is set up, with its pins and with its colors corrected; `display` is null without one.
struct ChosenDisplay {
    const Display* display = nullptr;
    DisplayPins pins{};
    bool inverted = false;
    bool red_and_blue_swapped = false;
};

/// The connection to a display's controller.
class DisplayWire {
   public:
    virtual void send(uint8_t command, const uint8_t* values, size_t count) = 0;
    virtual void wait(uint32_t ms) = 0;

   protected:
    ~DisplayWire() = default;
};

/// What the controller takes before a picture: RGB565 colors, high byte first, row by row from the top left corner.
inline constexpr uint8_t kPixelsCommand = 0x2C;
/// Makes the controller ready for kPixelsCommand. Takes 0.3 s.
void start_display(const ChosenDisplay& chosen, DisplayWire& wire);

}
