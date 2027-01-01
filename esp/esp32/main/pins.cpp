#include "pins.hpp"

#include "driver/gpio.h"
#include "esp_private/esp_gpio_reserve.h"
#include "setup_mode.hpp"

bool can_receive(int pin) {
    return GPIO_IS_VALID_GPIO(pin) && pin != setup_mode::kBootButton && !esp_gpio_is_reserved(BIT64(pin));
}

bool can_send(int pin) { return GPIO_IS_VALID_OUTPUT_GPIO(pin) && can_receive(pin); }
