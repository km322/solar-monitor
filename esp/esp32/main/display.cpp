#include "display.hpp"

#include <algorithm>
#include <new>

#include "esp_heap_caps.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "net.hpp"
#include "panel.hpp"
#include "pins.hpp"

namespace display {
namespace {

constexpr char kTag[] = "display";
constexpr uint32_t kStackBytes = 5 * 1024;
/// Below every other task of the board.
constexpr UBaseType_t kPriority = 1;
/// How often to look for something new: soon at the start, when there is nothing to show yet.
constexpr uint32_t kReadEveryTicks = 30'000 / solar::kTickMs;
constexpr uint32_t kFirstReadEveryTicks = 3'000 / solar::kTickMs;
/// Each dot of the picture is 2 x 2 pixels. So many rows of dots are drawn at a time.
constexpr int kDotPixels = 2;
constexpr int kRows = 4;
/// Of 255.
constexpr uint32_t kDayLight = 255, kNightLight = 24;

struct Task {
    const solar::ChosenDisplay chosen;
    const Sources sources;
    uint16_t* const line;
    solar::Screen screen;
    solar::Palette palette;
    char dots[solar::kMaxDisplayWidth / kDotPixels * kRows];
};

void read(Task& task) {
    const Sources& from = task.sources;
    {
        const solar::Guard guard(from.lock);
        task.screen = solar::read_screen({from.history, from.zone, from.logger.status(), {}, from.clock.now()},
                                         from.clock.is_set(), net::address().view());
    }
    solar::make_palette(task.screen, task.palette);
    for (uint16_t& color : task.palette) color = panel::wire_order(color);
}

void draw(Task& task, uint32_t tick) {
    const int lines = task.chosen.display->height;
    const int width = task.chosen.display->width / kDotPixels, height = (lines + kDotPixels - 1) / kDotPixels;
    for (int y = 0; y < height; ++y) {
        if (y % kRows == 0) {
            solar::Canvas canvas(task.dots, width, height, y, kRows);
            solar::draw_screen(canvas, task.screen, tick);
        }
        const char* const row = task.dots + y % kRows * width;
        for (int x = 0; x < width; ++x) {
            std::fill_n(task.line + x * kDotPixels, kDotPixels, task.palette[static_cast<int>(row[x])]);
        }
        for (int line = y * kDotPixels; line < std::min((y + 1) * kDotPixels, lines); ++line) {
            panel::send_line(line, task.line);
        }
    }
}

void run(void* argument) {
    Task& task = *static_cast<Task*>(argument);
    if (!panel::start(task.chosen)) {
        ESP_LOGE(kTag, "cannot start the display");
        vTaskDelete(nullptr);
    }
    TickType_t woken = xTaskGetTickCount();
    for (uint32_t tick = 0;; ++tick) {
        const bool is_waiting = task.screen.state == solar::Screen::State::kWaiting;
        if (tick % (is_waiting ? kFirstReadEveryTicks : kReadEveryTicks) == 0) read(task);
        draw(task, tick);
        panel::set_light(task.screen.night ? kNightLight : kDayLight);
        xTaskDelayUntil(&woken, pdMS_TO_TICKS(solar::kTickMs));
    }
}

}

bool usable(const solar::DisplayPins& pins) {
    const auto can_do_without = [](int pin) { return pin == solar::kNoPin || can_send(pin); };
    return can_send(pins.cs) && can_send(pins.sck) && can_send(pins.mosi) && can_send(pins.dc) &&
           can_do_without(pins.reset) && can_do_without(pins.light);
}

void start(const solar::ChosenDisplay& chosen, const Sources& sources) {
    if (!chosen.display || !usable(chosen.pins)) return;
    auto* const line =
        static_cast<uint16_t*>(heap_caps_malloc(chosen.display->width * sizeof(uint16_t), MALLOC_CAP_DMA));
    auto* const task = new (std::nothrow) Task{chosen, sources, line, {}, {}, {}};
    if (!line || !task || xTaskCreate(run, "display", kStackBytes, task, kPriority, nullptr) != pdPASS) {
        ESP_LOGE(kTag, "not enough memory for the display");
    }
}

}
