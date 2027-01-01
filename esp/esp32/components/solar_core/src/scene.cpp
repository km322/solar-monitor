#include "scene.hpp"

#include <algorithm>
#include <cstdlib>

#include "pictures.hpp"
#include "solar/energy.hpp"

namespace solar {
namespace {

using C = Color;

/// Rows between the horizon, the ground that everything stands on, and the bottom of the scene.
constexpr int kHorizonRows = 26;
constexpr int kGroundRows = 7;

/// Between 0 and `size`, the same for the same `seed`.
int scatter(int seed, int size) { return static_cast<int>(seed * 2654435761u >> 16) % size; }

void draw_sun(Canvas& canvas, int x, int y, uint32_t tick) {
    canvas.picture(x, y, kSun);
    const int out = static_cast<int>(tick / 6 % 2);
    for (int far : {-4 - out, width_of(kSun) + 2 + out}) {
        canvas.fill(x + 5, y + far, 2, 2, C::kSun);
        canvas.fill(x + far, y + 5, 2, 2, C::kSun);
    }
    for (int dx : {-1, width_of(kSun)}) {
        for (int dy : {-1, width_of(kSun)}) canvas.dot(x + dx, y + dy, C::kSun);
    }
}

void draw_stars(Canvas& canvas, int rows, uint32_t tick) {
    for (int i = 0; i < canvas.width() / 4; ++i) {
        const bool blinks = i % 4 == 0 && (tick / 4 + i) % 8 == 0;
        if (!blinks) canvas.dot(scatter(i + 1, canvas.width()), scatter(i + 90, rows), i % 3 ? C::kSkyLow : C::kTrim);
    }
}

void draw_sky(Canvas& canvas, const Screen& screen, int horizon, uint32_t tick) {
    const int width = canvas.width();
    const int middle = horizon * 2 / 5, low = horizon * 4 / 5;
    canvas.fill(0, 0, width, middle, C::kSkyHigh);
    canvas.fill(0, middle, width, low - middle, C::kSkyMiddle);
    canvas.fill(0, low, width, horizon - low, C::kSkyLow);
    for (int x = 0; x < width; x += 2) {
        canvas.dot(x, middle, C::kSkyHigh);
        canvas.dot(x, low, C::kSkyMiddle);
        canvas.dot(x + 1, middle - 2, C::kSkyMiddle);
        canvas.dot(x + 1, low - 2, C::kSkyLow);
    }
    const int way = screen.sky_percent;
    const int x = 6 + (width - 24) * way / 100;
    const int y = horizon - 13 - (horizon - 18) * 4 * way * (100 - way) / 10'000;
    if (screen.night) {
        draw_stars(canvas, low, tick);
        canvas.picture(x, y, kMoon);
    } else if (screen.state != Screen::State::kOffline) {
        draw_sun(canvas, x, y, tick);
    }
    const int round = width + 2 * width_of(kCloud);
    for (int i = 0; i < screen.clouds; ++i) {
        const int place = (static_cast<int>(tick / 10) + 30 + i * round * 2 / 5) % round;
        canvas.picture(place - width_of(kCloud), 3 + i * 9 % 14, kCloud);
    }
}

void draw_land(Canvas& canvas, int horizon, int bottom) {
    constexpr struct {
        int x, height;
    } kPeaks[] = {{18, 13}, {52, 19}, {84, 12}, {112, 17}, {146, 12}};
    for (const auto& peak : kPeaks) {
        for (int row = 0; row < peak.height; ++row) {
            canvas.fill(peak.x - row - 1, horizon - peak.height + row, 2 * row + 2, 1, row < 4 ? C::kSnow : C::kPeak);
        }
    }
    for (int x = 0; x < canvas.width(); ++x) {
        const int wave = (x + 30) % 80 - 40;
        canvas.fill(x, horizon - 7 + wave * wave / 230, 1, 9, C::kHill);
    }
    canvas.fill(0, horizon + 2, canvas.width(), bottom - horizon - 2, C::kGrass);
    for (int i = 0; i < canvas.width() / 4; ++i) {
        const int x = scatter(i + 7, canvas.width()), y = horizon + 4 + scatter(i + 50, bottom - horizon - 5);
        canvas.fill(x, y, 2, 1, C::kGrassDark);
        canvas.dot(x + 2, y - 1, C::kGrassDark);
    }
}

/// One of the panels blinks while any real one needs a look.
void draw_panels(Canvas& canvas, const Screen& screen, int x, int ground, uint32_t tick) {
    const int y = ground - height_of(kPanels);
    canvas.picture(x, y, kPanels);
    if (!screen.problems) return;
    const int blink = static_cast<int>(tick / 4 % 2);
    if (blink) canvas.picture(x + kBadPanelX, y + kBadPanelY, kBadPanel);
    canvas.picture(x + kBadPanelX + 3, y + kBadPanelY - height_of(kMark) - 4 - blink, kMark);
}

/// Energy on its way: blocks that move from one end to the arrow at the other.
void draw_flow(Canvas& canvas, int from, int to, int y, Color color, uint32_t tick) {
    const int way = to > from ? 1 : -1;
    const int length = std::abs(to - from);
    canvas.fill(std::min(from, to), y - 1, length + 1, 5, C::kSand);
    for (int i = static_cast<int>(tick % 8); i < length - 8; i += 8) {
        canvas.fill(from + way * i - (way < 0 ? 4 : 0), y, 5, 3, color);
    }
    for (int i = 0; i < 5; ++i) canvas.fill(to - way * i, y + 1 - i, 1, 2 * i + 1, color);
}

struct Paint {
    Color color;
    uint32_t rgb;
};
/// The dark card of style.css with its texts, and its colors of solar, home, grid, alarm and sun.
constexpr Paint kCardPaints[] = {
    {C::kInk, 0x1A1A19},   {C::kEdge, 0x45453F}, {C::kMuted, 0xA3A29B}, {C::kWhite, 0xFCFCFB}, {C::kSolar, 0xEB6834},
    {C::kHome, 0x3987E5},  {C::kGrid, 0x1DB981}, {C::kAlert, 0xD03B3B}, {C::kSun, 0xF9C440}};

struct ScenePaint {
    Color color;
    uint32_t noon, low_sun, night;
};
/// Close to scene/light.js.
constexpr ScenePaint kScenePaints[] = {
    {C::kSkyHigh, 0x2F7ECB, 0x44619C, 0x0A1230},
    {C::kSkyMiddle, 0x74B4E6, 0xD3A0A0, 0x152450},
    {C::kSkyLow, 0xB9DDF2, 0xFFCB86, 0x2F4274},
    {C::kCloud, 0xFFFFFF, 0xECD0BE, 0x3D4A7A},
    {C::kCloudShade, 0xCFE0EE, 0xCBBBB3, 0x2A3560},
    {C::kPeak, 0x8FA9C6, 0xA09698, 0x26335E},
    {C::kSnow, 0xE6EEF5, 0xDBC4B7, 0x56649A},
    {C::kHill, 0xA9CB84, 0xB2AD6C, 0x1D3050},
    {C::kGrass, 0x8CC063, 0x9EA655, 0x18343E},
    {C::kGrassDark, 0x6AA352, 0x88924A, 0x10242E},
    {C::kLeaf, 0x4F9142, 0x76863F, 0x1C443C},
    {C::kPine, 0x2F6B4A, 0x606D45, 0x123030},
    {C::kWood, 0x7A5230, 0x925C33, 0x2A2430},
    {C::kSand, 0xE2D8C2, 0xD8B695, 0x3E4462},
    {C::kWall, 0xF4F1E8, 0xE4C6AF, 0x6F7699},
    {C::kWallShade, 0xD8D4C6, 0xD1B398, 0x565C80},
    {C::kTrim, 0xFFFFFF, 0xECD0BE, 0xB9C3F0},
    {C::kRoof, 0x3E5F98, 0x6A6579, 0x2E4076},
    {C::kRoofDark, 0x2C4674, 0x5E5461, 0x1F2C56},
    {C::kBrick, 0xA4502F, 0xAF5B33, 0x6A3A3A},
    {C::kGlass, 0x3D78B8, 0x6A758E, 0xF9C440},
    {C::kPanel, 0x1E3C78, 0x554D64, 0x17234A},
    {C::kPanelLine, 0xC9D3E0, 0xC7B2A9, 0x6A76A8},
    {C::kPanelShine, 0x4F78B8, 0x76758E, 0x2C3E70},
    {C::kSteel, 0x4A5564, 0x725E56, 0x8890B8},
};
constexpr uint32_t kGray = 0x8A97A6;
constexpr int kOfflineGrayPercent = 65;
/// The sun is low for so many percent of the day at each end.
constexpr int kLowSunPercent = 14;

/// `percent` of the way from one color to the other.
uint32_t mix(uint32_t from, uint32_t to, int percent) {
    uint32_t mixed = 0;
    for (int shift : {0, 8, 16}) {
        const int a = from >> shift & 0xFF, b = to >> shift & 0xFF;
        mixed |= static_cast<uint32_t>(a + (b - a) * percent / 100) << shift;
    }
    return mixed;
}

uint16_t rgb565(uint32_t rgb) {
    return static_cast<uint16_t>((rgb >> 8 & 0xF800) | (rgb >> 5 & 0x07E0) | (rgb >> 3 & 0x001F));
}

}

void make_palette(const Screen& screen, Palette& palette) {
    for (const Paint& paint : kCardPaints) palette[static_cast<int>(paint.color)] = rgb565(paint.rgb);
    const int to_dark = std::min<int>(screen.sky_percent, 100 - screen.sky_percent);
    const int low = std::max(0, 100 - to_dark * 100 / kLowSunPercent);
    const int gray = screen.state == Screen::State::kOffline ? kOfflineGrayPercent : 0;
    for (const ScenePaint& paint : kScenePaints) {
        const uint32_t lit = screen.night ? paint.night : mix(paint.noon, paint.low_sun, low);
        palette[static_cast<int>(paint.color)] = rgb565(mix(lit, kGray, gray));
    }
}

void draw_scene(Canvas& canvas, const Screen& screen, int bottom, uint32_t tick) {
    const int horizon = bottom - kHorizonRows, ground = bottom - kGroundRows, path = bottom - 5;
    const int house = canvas.width() / 2 - 24, pylon = canvas.width() - width_of(kPylon);
    const int door = house + 22, wall = house + 35, mast = pylon + 11;
    draw_sky(canvas, screen, horizon, tick);
    draw_land(canvas, horizon, bottom);
    canvas.picture(-2, ground - 28, kPine);
    canvas.picture(16, ground - 28, kPine);
    canvas.picture(7, ground - 24, kPine);
    const int pylon_top = std::max(0, ground - 3 - height_of(kPylon));
    canvas.picture(pylon, pylon_top, kPylon, std::min(height_of(kPylon), ground - 3 - pylon_top));
    canvas.picture(house + 46, ground - height_of(kTree), kTree);
    draw_panels(canvas, screen, 2, ground, tick);
    canvas.picture(house - 2, ground - height_of(kHouse), kHouse);
    if (screen.state == Screen::State::kProducing) draw_flow(canvas, 26, door, path, C::kSolar, tick);
    const Micro grid = screen.grid_kw.value_or(0);
    if (grid > kFlowKw) draw_flow(canvas, mast, wall, path, C::kGrid, tick);
    if (grid < -kFlowKw) draw_flow(canvas, wall, mast, path, C::kGrid, tick);
}

}
