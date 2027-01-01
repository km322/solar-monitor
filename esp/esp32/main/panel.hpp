#pragma once

#include <cstdint>

#include "solar/display.hpp"

/// The display's controller: panel_spi.cpp for a real one, panel_qemu.cpp for the emulator's.
namespace panel {

/// False without the memory or the pins for it.
bool start(const solar::ChosenDisplay& chosen);

/// An RGB565 color with its bytes in the order that send_line() needs.
uint16_t wire_order(uint16_t color);

/// The next line of the picture, which has to come whole and from top to bottom. `pixels` is memory for DMA.
void send_line(int line, const uint16_t* pixels);

/// From 0 to 255.
void set_light(uint32_t brightness);

}
