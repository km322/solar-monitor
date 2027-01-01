#pragma once

#include <optional>

#include "solar/api.hpp"
#include "solar/canvas.hpp"
#include "solar/types.hpp"

namespace solar {

/// What the small display shows, read under the lock and drawn without it.
struct Screen {
    enum class State : uint8_t { kWaiting, kOffline, kResting, kProducing };
    State state = State::kWaiting;
    bool night = false;
    /// How much of the day, or of the night, is over: where the sun or the moon is.
    uint8_t sky_percent = 50;
    /// 0 to 3.
    uint8_t clouds = 1;
    /// Panels that need a look.
    uint8_t problems = 0;
    /// Nothing = not known. Grid power is above 0 when buying.
    std::optional<Micro> solar_kw, home_kw, grid_kw, today_kwh;
    /// While waiting, the board's address; while offline, when the last reading came.
    Text<16> note;
};

/// Needs the lock. Nothing stored counts as current before the time is known. `address` is the board's own, empty
/// without a network.
Screen read_screen(const ApiContext& context, bool time_is_known, std::string_view address);

/// How long one step of the moving picture stays.
inline constexpr uint32_t kTickMs = 200;

/// RGB565 by Color letter.
using Palette = uint16_t[128];
/// The colors in the light of the moment.
void make_palette(const Screen& screen, Palette& palette);

/// The picture at a step. It fits any size from 120 x 67 on. Where the height is not enough for everything, the numbers
/// and the message take turns.
void draw_screen(Canvas& canvas, const Screen& screen, uint32_t tick);

}
