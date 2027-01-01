#pragma once

#include "solar/screen.hpp"

namespace solar {

/// The house with its panels, the sky and the grid, down to the row `bottom`.
void draw_scene(Canvas& canvas, const Screen& screen, int bottom, uint32_t tick);

}
