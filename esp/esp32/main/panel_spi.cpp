#include "sdkconfig.h"

#if !CONFIG_SM_NETWORK_QEMU

#include "driver/gpio.h"
#include "driver/ledc.h"
#include "driver/spi_master.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "panel.hpp"

namespace panel {
namespace {

constexpr int kSpeedHz = 20'000'000;
#if SOC_SPI_PERIPH_NUM > 2
/// The SD card has SPI2_HOST.
constexpr spi_host_device_t kHost = SPI3_HOST;
#else
constexpr spi_host_device_t kHost = SPI2_HOST;
#endif

size_t g_line_bytes;
gpio_num_t g_dc;
spi_device_handle_t g_spi;
bool g_has_light = false;

void send_command(uint8_t command) {
    spi_transaction_t transaction = {};
    transaction.flags = SPI_TRANS_USE_TXDATA;
    transaction.length = 8;
    transaction.tx_data[0] = command;
    gpio_set_level(g_dc, 0);
    spi_device_transmit(g_spi, &transaction);
}

void send_data(const void* bytes, size_t count) {
    spi_transaction_t transaction = {};
    transaction.length = count * 8;
    transaction.tx_buffer = bytes;
    gpio_set_level(g_dc, 1);
    spi_device_transmit(g_spi, &transaction);
}

class SpiWire final : public solar::DisplayWire {
   public:
    void send(uint8_t command, const uint8_t* values, size_t count) override {
        send_command(command);
        if (count) send_data(values, count);
    }
    void wait(uint32_t ms) override { vTaskDelay(pdMS_TO_TICKS(ms)); }
};

void pulse_reset(gpio_num_t pin) {
    gpio_set_direction(pin, GPIO_MODE_OUTPUT);
    for (int level : {0, 1}) {
        gpio_set_level(pin, level);
        vTaskDelay(pdMS_TO_TICKS(20));
    }
}

bool start_light(int pin) {
    ledc_timer_config_t timer = {};
    timer.speed_mode = LEDC_LOW_SPEED_MODE;
    timer.duty_resolution = LEDC_TIMER_8_BIT;
    timer.freq_hz = 5'000;
    ledc_channel_config_t channel = {};
    channel.speed_mode = LEDC_LOW_SPEED_MODE;
    channel.gpio_num = pin;
    return ledc_timer_config(&timer) == ESP_OK && ledc_channel_config(&channel) == ESP_OK;
}

}

bool start(const solar::ChosenDisplay& chosen) {
    const solar::DisplayPins& pins = chosen.pins;
    g_line_bytes = chosen.display->width * sizeof(uint16_t);
    g_dc = static_cast<gpio_num_t>(pins.dc);
    spi_bus_config_t bus = {};
    bus.mosi_io_num = pins.mosi;
    bus.sclk_io_num = pins.sck;
    bus.miso_io_num = bus.quadwp_io_num = bus.quadhd_io_num = -1;
    spi_device_interface_config_t device = {};
    device.clock_speed_hz = kSpeedHz;
    device.spics_io_num = pins.cs;
    device.queue_size = 1;
    if (spi_bus_initialize(kHost, &bus, SPI_DMA_CH_AUTO) != ESP_OK ||
        spi_bus_add_device(kHost, &device, &g_spi) != ESP_OK) {
        return false;
    }
    gpio_set_direction(g_dc, GPIO_MODE_OUTPUT);
    if (pins.reset != solar::kNoPin) pulse_reset(static_cast<gpio_num_t>(pins.reset));
    SpiWire wire;
    solar::start_display(chosen, wire);
    g_has_light = pins.light != solar::kNoPin && start_light(pins.light);
    return true;
}

uint16_t wire_order(uint16_t color) { return __builtin_bswap16(color); }

void send_line(int line, const uint16_t* pixels) {
    if (line == 0) send_command(solar::kPixelsCommand);
    send_data(pixels, g_line_bytes);
}

void set_light(uint32_t brightness) {
    if (!g_has_light) return;
    ledc_set_duty(LEDC_LOW_SPEED_MODE, LEDC_CHANNEL_0, brightness);
    ledc_update_duty(LEDC_LOW_SPEED_MODE, LEDC_CHANNEL_0);
}

}

#endif
