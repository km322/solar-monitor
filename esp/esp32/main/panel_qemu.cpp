#include "sdkconfig.h"

#if CONFIG_SM_NETWORK_QEMU

#include <cstring>

#include "panel.hpp"

namespace panel {
namespace {

/// Of QEMU's device display.esp.rgb.
struct Registers {
    uint32_t version, size, from, to;
    const void* pixels;
    uint32_t update, bits;
};
volatile Registers& g_registers = *reinterpret_cast<volatile Registers*>(0x21000000);
uint16_t* const g_picture = reinterpret_cast<uint16_t*>(0x20000000);

int g_width, g_height;

}

bool start(const solar::ChosenDisplay& chosen) {
    g_width = chosen.display->width;
    g_height = chosen.display->height;
    g_registers.size = g_width << 16 | g_height;
    g_registers.bits = 16;
    return true;
}

uint16_t wire_order(uint16_t color) { return color; }

void send_line(int line, const uint16_t* pixels) {
    std::memcpy(g_picture + line * g_width, pixels, g_width * sizeof *pixels);
    if (line < g_height - 1) return;
    g_registers.from = 0;
    g_registers.to = g_width << 16 | g_height;
    g_registers.pixels = g_picture;
    g_registers.update = 1;
}

void set_light(uint32_t) {}

}

#endif
