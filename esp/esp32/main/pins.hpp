#pragma once

/// Whether the board can send or receive on a GPIO number: false for a pin that this chip doesn't have, or that its
/// flash or the BOOT button uses.
bool can_send(int pin);
bool can_receive(int pin);
