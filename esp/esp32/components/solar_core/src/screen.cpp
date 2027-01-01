#include "solar/screen.hpp"

#include <algorithm>
#include <cstdio>
#include <cstdlib>

#include "scene.hpp"
#include "solar/energy.hpp"
#include "solar/number.hpp"
#include "solar/panels.hpp"

namespace solar {
namespace {

using C = Color;

/// The numbers, and the message under them or in their place.
constexpr int kNumbersHeight = 26;
constexpr int kMessageHeight = 20;
/// From this height on both fit.
constexpr int kFullHeight = 104;
constexpr uint32_t kTurnTicks = 8'000 / kTickMs;
constexpr int kBig = 2;
constexpr int kUnitGap = 2;
constexpr int kWordGap = 4;

/// From sunrise to noon at 37 degrees north in the middle of each month, in minutes.
constexpr int kHalfDay[] = {295, 325, 360, 395, 424, 440, 432, 406, 372, 337, 304, 288};
/// What a panel makes in full sun.
constexpr Micro kFullPanelKw = 320'000;
/// Between these parts of the day the sun is high enough for the power to tell of clouds.
constexpr int kTellingFrom = 15, kTellingTo = 85;

/// Noon is at 12 in winter time and at 1 PM in summer time. It is day for as long as the panels make power, because the
/// days of a home farther north are longer than those of the table.
void find_sun(const TimeZone& zone, Time now, Screen& screen) {
    const LocalTime local = zone.local(now);
    const bool summer = zone.offset(now) > zone.offset(zone.midnight({local.date.year, 1, 1}));
    const int half = kHalfDay[local.date.month - 1];
    int minute = local.hour * 60 + local.minute - (summer ? 780 : 720);
    if (screen.state == Screen::State::kProducing) minute = std::clamp(minute, -half, half);
    screen.night = minute < -half || minute > half;
    const int since = screen.night ? (minute - half + 1'440) % 1'440 : minute + half;
    screen.sky_percent = static_cast<uint8_t>(since * 100 / (screen.night ? 1'440 - 2 * half : 2 * half));
}

uint8_t clouds_from(const Screen& screen, int panels) {
    const int way = screen.sky_percent;
    if (screen.night || !screen.solar_kw || !panels || way < kTellingFrom || way > kTellingTo) return 1;
    const Micro clear = panels * kFullPanelKw * 4 * way * (100 - way) / 10'000;
    return *screen.solar_kw * 2 > clear ? 1 : *screen.solar_kw * 4 > clear ? 2 : 3;
}

/// "12:05 PM" on the same day, "JUN 30" later.
Text<16> since_text(const TimeZone& zone, Time then, Time now) {
    const LocalTime local = zone.local(then);
    char text[16];
    if (now - then < kDaySeconds) {
        std::snprintf(text, sizeof text, "%d:%02d %s", local.hour % 12 ? local.hour % 12 : 12, local.minute,
                      local.hour < 12 ? "AM" : "PM");
    } else {
        constexpr char kMonths[] = "JANFEBMARAPRMAYJUNJULAUGSEPOCTNOVDEC";
        std::snprintf(text, sizeof text, "%.3s %d", kMonths + 3 * (local.date.month - 1), local.date.day);
    }
    return Text<16>(text);
}

/// With as many decimals, two at most, as `digits` leaves room for: "4.75", "17.1" and "120" for 3.
NumberText short_number(std::optional<Micro> value, int digits) {
    if (!value) return {"--", 2};
    for (int decimals = 2;; --decimals) {
        const NumberText number = shown_number(*value, decimals);
        const std::string_view text = number.view();
        const auto used = std::count_if(text.begin(), text.end(), [](char c) { return c >= '0' && c <= '9'; });
        if (used <= digits || decimals == 0) return number;
    }
}

int value_width(const NumberText& number, std::string_view unit) {
    return text_width(number.view(), kBig) + kUnitGap + text_width(unit);
}

void draw_value(Canvas& canvas, int x, int y, const NumberText& number, std::string_view unit) {
    canvas.text(x, y, number.view(), C::kWhite, kBig);
    canvas.text(x + text_width(number.view(), kBig) + kUnitGap, y + kLetterRows, unit, C::kMuted);
}

/// Big if it fits, in the middle either way.
void draw_line(Canvas& canvas, int y, std::string_view text, Color color, int scale = 1) {
    if (text_width(text, scale) > canvas.width()) return draw_line(canvas, y + kLetterRows / 2, text, color);
    canvas.text((canvas.width() - text_width(text, scale)) / 2, y, text, color, scale);
}

struct Figure {
    std::string_view word;
    std::optional<Micro> kw;
    Color color;
};

/// Side by side with the same space between them.
void draw_figures(Canvas& canvas, const Figure* figures, int count, int top) {
    NumberText numbers[3];
    int widths[3];
    int space = 0;
    for (int digits = 3; digits >= 2; --digits) {
        space = canvas.width();
        for (int i = 0; i < count; ++i) {
            numbers[i] = short_number(figures[i].kw, digits);
            widths[i] = std::max(text_width(figures[i].word), value_width(numbers[i], "kW"));
            space -= widths[i];
        }
        if (space > count * kWordGap) break;
    }
    int x = 0;
    for (int i = 0; i < count; ++i) {
        x += space / (count + 1);
        canvas.text(x + (widths[i] - text_width(figures[i].word)) / 2, top + 3, figures[i].word, figures[i].color);
        draw_value(canvas, x + (widths[i] - value_width(numbers[i], "kW")) / 2, top + 11, numbers[i], "kW");
        x += widths[i];
    }
}

void draw_numbers(Canvas& canvas, const Screen& screen, int top) {
    if (screen.state == Screen::State::kWaiting) {
        const bool online = !screen.note.empty();
        draw_line(canvas, top + 3, online ? "WAITING FOR A READING" : "SOLAR MONITOR", C::kMuted);
        return draw_line(canvas, top + 11, online ? screen.note.view() : "STARTING", C::kWhite, kBig);
    }
    if (screen.state == Screen::State::kOffline) {
        draw_line(canvas, top + 3, "NO CONNECTION SINCE", C::kMuted);
        return draw_line(canvas, top + 11, screen.note.view(), C::kWhite, kBig);
    }
    Figure figures[3];
    int count = 0;
    if (screen.state == Screen::State::kProducing || !screen.home_kw) {
        figures[count++] = {"MAKING", screen.solar_kw, C::kSolar};
    }
    if (screen.home_kw) figures[count++] = {"USING", screen.home_kw, C::kHome};
    if (const std::optional<Micro> grid = screen.grid_kw) {
        const char* const word = *grid < -kFlowKw ? "SENDING" : *grid > kFlowKw ? "BUYING" : "IDLE";
        figures[count++] = {word, std::abs(*grid), C::kGrid};
    }
    draw_figures(canvas, figures, count, top);
}

void draw_today(Canvas& canvas, const Screen& screen, int top) {
    if (screen.state == Screen::State::kWaiting) {
        return draw_line(canvas, top + 7, screen.note.empty() ? "JOINING THE WI-FI" : "SOLAR-MONITOR.LOCAL", C::kMuted);
    }
    if (screen.state == Screen::State::kOffline) return draw_line(canvas, top + 7, "PANELS KEEP WORKING", C::kMuted);
    const NumberText number = short_number(screen.today_kwh, 3);
    const int word = text_width("MADE TODAY") + kWordGap;
    const int x = (canvas.width() - word - value_width(number, "kWh")) / 2;
    canvas.text(x, top + 11, "MADE TODAY", C::kMuted);
    draw_value(canvas, x + word, top + 4, number, "kWh");
}

void draw_problem(Canvas& canvas, const Screen& screen, int top) {
    const bool one = screen.problems == 1;
    char panels[16];
    std::snprintf(panels, sizeof panels, one ? "%d PANEL" : "%d PANELS", screen.problems);
    const int rest = kWordGap + text_width("A LOOK");
    const int scale = text_width(panels, kBig) + rest < canvas.width() ? kBig : 1;
    const int x = (canvas.width() - text_width(panels, scale) - rest) / 2;
    canvas.fill(0, top, canvas.width(), kMessageHeight, C::kAlert);
    canvas.text(x, top + (kMessageHeight - kLetterRows * scale) / 2, panels, C::kWhite, scale);
    canvas.text(x + text_width(panels, scale) + kWordGap, top + 2, one ? "NEEDS" : "NEED", C::kWhite);
    canvas.text(x + text_width(panels, scale) + kWordGap, top + 11, "A LOOK", C::kWhite);
}

/// Whether any panel needs a look, in turn with the energy of today.
void draw_message(Canvas& canvas, const Screen& screen, int top, uint32_t turn) {
    screen.problems && turn % 2 == 0 ? draw_problem(canvas, screen, top) : draw_today(canvas, screen, top);
}

}

Screen read_screen(const ApiContext& context, bool time_is_known, std::string_view address) {
    Screen screen;
    const std::optional<StoredReading> latest = context.history.latest();
    if (!time_is_known || !latest) {
        screen.note.assign(address);
    } else if (context.now - latest->polled > kStaleSiteSeconds) {
        screen.state = Screen::State::kOffline;
        screen.note = since_text(context.zone, latest->polled, context.now);
    } else {
        const SiteReading& site = latest->site;
        if (site.solar_kw) screen.solar_kw = std::max<Micro>(*site.solar_kw, 0);
        screen.home_kw = site.home_kw;
        screen.grid_kw = site.grid_kw;
        screen.state = site.solar_kw.value_or(0) > kProducingKw ? Screen::State::kProducing : Screen::State::kResting;
        screen.today_kwh =
            context.history.energy(context.zone.day_start(context.now), context.zone.next_midnight(context.now)).solar;
        screen.problems = static_cast<uint8_t>(count_problems(context));
    }
    if (time_is_known) find_sun(context.zone, context.now, screen);
    screen.clouds = clouds_from(screen, PanelNumbers(context.history).count());
    return screen;
}

void draw_screen(Canvas& canvas, const Screen& screen, uint32_t tick) {
    const bool full = canvas.height() >= kFullHeight;
    const int bottom = canvas.height() - kNumbersHeight - (full ? kMessageHeight : 0);
    const uint32_t turn = tick / kTurnTicks;
    draw_scene(canvas, screen, bottom, tick);
    canvas.fill(0, bottom, canvas.width(), canvas.height() - bottom, C::kInk);
    if (full || turn % 2 == 0) draw_numbers(canvas, screen, bottom);
    if (full) {
        canvas.fill(5, bottom + kNumbersHeight, canvas.width() - 10, 1, C::kEdge);
        draw_message(canvas, screen, bottom + kNumbersHeight, turn);
    } else if (turn % 2) {
        draw_message(canvas, screen, bottom + (kNumbersHeight - kMessageHeight) / 2, turn / 2);
    }
}

}
