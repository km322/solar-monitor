#include "solar/screen.hpp"

#include <algorithm>
#include <string>
#include <vector>

#include "expect.hpp"
#include "fake_history.hpp"

using namespace solar;

namespace {

using State = Screen::State;

struct Size {
    int width, height;
};
/// The sizes of all displays in dots of 2 x 2 pixels.
constexpr Size kSizes[] = {{160, 120}, {120, 120}, {160, 86}, {120, 68}};
/// A low display has room for only one line of text under the scene.
bool is_low(Size size) { return size.height < 104; }
int scene_dots(Size size) { return size.width * (size.height - (is_low(size) ? 26 : 46)); }
/// There: the numbers, a problem, the numbers, the energy of today.
constexpr uint32_t kTurns[] = {5, 45, 85, 125};

struct Picture {
    Size size;
    std::string dots;
    char at(int x, int y) const { return dots[y * size.width + x]; }
};

Picture draw(const Screen& screen, Size size, uint32_t tick, int rows) {
    Picture picture{size, ""};
    for (int top = 0; top < size.height; top += rows) {
        std::string dots(size.width * rows, ' ');
        Canvas canvas(dots.data(), size.width, size.height, top, rows);
        draw_screen(canvas, screen, tick);
        picture.dots += dots;
    }
    picture.dots.resize(size.width * size.height);
    return picture;
}
Picture draw(const Screen& screen, Size size, uint32_t tick = kTurns[0]) {
    return draw(screen, size, tick, size.height);
}

/// Whether the picture has the whole text in one color, with nothing of that color next to it.
bool shows(const Picture& picture, std::string_view text, int scale = 1) {
    const int width = text_width(text, scale) + 2, height = kLetterRows * scale + 2;
    std::string mask(width * height, ' ');
    Canvas(mask.data(), width, height, 0, height).text(1, 1, text, Color::kWhite, scale);
    const auto is_at = [&](int left, int top) {
        const int first = static_cast<int>(mask.find('\''));
        const char color = picture.at(left + first % width, top + first / width);
        for (int i = 0; i < width * height; ++i) {
            if ((mask[i] == '\'') != (picture.at(left + i % width, top + i / width) == color)) return false;
        }
        return true;
    };
    for (int top = 0; top + height <= picture.size.height; ++top) {
        for (int left = 0; left + width <= picture.size.width; ++left) {
            if (is_at(left, top)) return true;
        }
    }
    return false;
}
bool shows_big(const Picture& picture, std::string_view text) { return shows(picture, text, 2); }

Screen power(State state, Micro solar_w, Micro home_w, Micro grid_w, Micro today_wh) {
    Screen screen;
    screen.state = state;
    screen.solar_kw = solar_w * 1'000;
    screen.home_kw = home_w * 1'000;
    screen.grid_kw = grid_w * 1'000;
    screen.today_kwh = today_wh * 1'000;
    return screen;
}

Screen day() { return power(State::kProducing, 4'750, 1'270, -3'480, 17'110); }
Screen evening() {
    Screen screen = power(State::kProducing, 420, 2'100, 1'680, 28'640);
    screen.sky_percent = 95;
    return screen;
}
Screen night() {
    Screen screen = power(State::kResting, 0, 610, 610, 31'270);
    screen.night = true;
    screen.sky_percent = 35;
    return screen;
}
Screen problem() {
    Screen screen = power(State::kProducing, 1'200, 1'300, 100, 9'400);
    screen.clouds = 3;
    screen.problems = 1;
    return screen;
}
Screen offline() {
    Screen screen;
    screen.state = State::kOffline;
    screen.note.assign("12:05 PM");
    return screen;
}
Screen waiting(std::string_view address) {
    Screen screen;
    screen.note.assign(address);
    return screen;
}

void test_what_is_written() {
    const Picture one = draw(day(), kSizes[0]);
    EXPECT(shows(one, "MAKING") && shows(one, "USING") && shows(one, "SENDING") && shows(one, "MADE TODAY"));
    EXPECT(shows_big(one, "4.75") && shows_big(one, "1.27") && shows_big(one, "3.48") && shows_big(one, "17.1"));
    EXPECT(shows(one, "kW") && shows(one, "kWh"));
    for (const Size size : kSizes) {
        const Picture in_the_evening = draw(evening(), size);
        EXPECT(shows(in_the_evening, "MAKING") && shows(in_the_evening, "USING") && shows(in_the_evening, "BUYING"));
        const Picture at_night = draw(night(), size);
        EXPECT(!shows(at_night, "MAKING") && shows(at_night, "USING") && shows(at_night, "BUYING"));
        EXPECT(shows_big(at_night, "0.61"));
        const Picture without_pvs = draw(offline(), size);
        EXPECT(shows(without_pvs, "NO CONNECTION SINCE") && shows_big(without_pvs, "12:05 PM"));
        EXPECT(shows(draw(offline(), size, kTurns[1]), "PANELS KEEP WORKING"));
        const Picture at_start = draw(waiting(""), size);
        EXPECT(shows(at_start, "SOLAR MONITOR") && shows_big(at_start, "STARTING"));
        EXPECT(shows(draw(waiting(""), size, kTurns[1]), "JOINING THE WI-FI"));
        const Picture before_readings = draw(waiting("192.168.100.200"), size);
        EXPECT(shows(before_readings, "WAITING FOR A READING"));
        EXPECT(shows(before_readings, "192.168.100.200", size.width == 160 ? 2 : 1));
        EXPECT(shows(draw(waiting("10.0.0.5"), size, kTurns[1]), "SOLAR-MONITOR.LOCAL"));
    }
}

/// 48 panels, and a house whose usage reads below zero.
void test_long_numbers_fit() {
    Screen screen = power(State::kProducing, 20'040, -12'340, -32'380, 131'400);
    screen.problems = 48;
    for (const Size size : kSizes) {
        const bool wide = size.width == 160;
        const Picture numbers = draw(screen, size);
        EXPECT(shows(numbers, "MAKING") && shows(numbers, "USING") && shows(numbers, "SENDING"));
        EXPECT(shows_big(numbers, wide ? "20.0" : "20") && shows_big(numbers, wide ? "-12.3" : "-12"));
        EXPECT(shows_big(numbers, wide ? "32.4" : "32"));
        const Picture today = draw(screen, size, is_low(size) ? kTurns[3] : kTurns[1]);
        EXPECT(shows(today, "MADE TODAY") && shows_big(today, "131") && shows(today, "kWh"));
        const Picture alarm = draw(screen, size, is_low(size) ? kTurns[1] : kTurns[0]);
        EXPECT(shows(alarm, "48 PANELS", wide ? 2 : 1) && shows(alarm, "NEED") && shows(alarm, "A LOOK"));
    }
    screen = power(State::kProducing, 9'996, -310, 20, 99'960);
    const Picture rounded = draw(screen, kSizes[0]);
    EXPECT(shows_big(rounded, "10.0") && shows_big(rounded, "-0.31") && shows_big(rounded, "100"));
    EXPECT(shows(rounded, "IDLE") && shows_big(rounded, "0.02"));
}

void test_missing_values() {
    Screen screen = day();
    screen.home_kw = screen.grid_kw = screen.today_kwh = std::nullopt;
    const Picture only_solar = draw(screen, kSizes[0]);
    EXPECT(shows(only_solar, "MAKING") && !shows(only_solar, "USING") && !shows(only_solar, "SENDING"));
    EXPECT(shows_big(only_solar, "--"));
    screen.state = State::kResting;
    screen.solar_kw = 0;
    EXPECT(shows(draw(screen, kSizes[0]), "MAKING") && shows_big(draw(screen, kSizes[0]), "0.00"));
}

/// Where the sun or the moon is, without the yellow door knob below it.
struct Place {
    int left = 1'000, right = 0, top = 1'000, dots = 0;
};
Place sky_light(const Picture& picture) {
    Place place;
    for (int y = 0; y < picture.size.height - 72; ++y) {
        for (int x = 0; x < picture.size.width; ++x) {
            if (picture.at(x, y) != '*') continue;
            place = {std::min(place.left, x), std::max(place.right, x), std::min(place.top, y), place.dots + 1};
        }
    }
    return place;
}

void test_the_sun_and_the_moon_cross_the_sky() {
    for (const bool is_night : {false, true}) {
        Screen screen = is_night ? night() : day();
        screen.clouds = 0;
        const auto at = [&](int percent) {
            screen.sky_percent = static_cast<uint8_t>(percent);
            return sky_light(draw(screen, kSizes[0]));
        };
        const Place noon = at(50);
        EXPECT(noon.dots > 50);
        for (int percent = 15; percent < 85; ++percent) {
            const Place now = at(percent), later = at(percent + 1);
            EXPECT(now.dots == noon.dots && now.left <= later.left && now.top >= noon.top);
            EXPECT(percent < 50 ? now.top >= later.top : now.top <= later.top);
        }
        EXPECT(at(0).left < 20 && at(100).right > 140);
        EXPECT(at(3).dots < noon.dots && at(97).dots < noon.dots);
    }
    EXPECT(sky_light(draw(offline(), kSizes[0])).dots == 0);
}

void test_the_picture_moves() {
    for (const Size size : kSizes) {
        EXPECT(draw(day(), size, 0).dots != draw(day(), size, 1).dots);
        const auto alarms = [&](uint32_t tick) {
            const Picture picture = draw(problem(), size, tick);
            return std::count(picture.dots.begin(), picture.dots.begin() + scene_dots(size), '!');
        };
        EXPECT(alarms(0) > 0 && alarms(4) > alarms(0));
    }
}

void test_pieces_make_the_whole_picture() {
    Palette palette;
    for (Screen screen : {day(), evening(), night(), problem(), offline(), waiting("")}) {
        std::fill(std::begin(palette), std::end(palette), 0);
        make_palette(screen, palette);
        const auto has_a_color = [&](char dot) { return palette[static_cast<int>(dot)] != 0; };
        for (const Size size : kSizes) {
            for (const uint32_t tick : {0U, 45U, 4'000'000'000U}) {
                const Picture whole = draw(screen, size, tick);
                EXPECT(whole.dots == draw(screen, size, tick, 4).dots);
                EXPECT(std::all_of(whole.dots.begin(), whole.dots.end(), has_a_color));
            }
        }
    }
}

uint32_t checksum(const void* bytes, size_t count) {
    uint32_t sum = 2'166'136'261;
    for (size_t i = 0; i < count; ++i) sum = (sum ^ static_cast<const uint8_t*>(bytes)[i]) * 16'777'619;
    return sum;
}

/// For looking at: each dot as 4 x 4 pixels.
void save(const Picture& picture, const Palette& palette, const std::string& name) {
    constexpr int kZoom = 4;
    const std::string path = "build/" + name + ".ppm";
    FILE* const file = std::fopen(path.c_str(), "wb");
    EXPECT(file);
    std::fprintf(stderr, "look at %s\n", path.c_str());
    std::fprintf(file, "P6 %d %d 255\n", picture.size.width * kZoom, picture.size.height * kZoom);
    for (int i = 0; i < picture.size.width * picture.size.height * kZoom * kZoom; ++i) {
        const int column = i % (picture.size.width * kZoom), row = i / (picture.size.width * kZoom);
        const uint16_t color = palette[static_cast<int>(picture.at(column / kZoom, row / kZoom))];
        for (int part : {(color >> 11) << 3, (color >> 5 & 63) << 2, (color & 31) << 3}) std::fputc(part, file);
    }
    std::fclose(file);
}

/// Checksums of the colors, and of the scene and the text under it for each of kSizes. They change when a picture does:
/// look at the one that the test saves, and if it is right, put in the new numbers.
struct Expected {
    const char* name;
    Screen screen;
    uint32_t colors;
    uint32_t parts[std::size(kSizes)][2];
};

bool is_as_expected(const Expected& expected) {
    bool right = true;
    const auto check = [&](const std::string& what, uint32_t sum, uint32_t wanted) {
        if (sum != wanted) std::fprintf(stderr, "%s: %s changed to 0x%08X\n", expected.name, what.c_str(), sum);
        right = right && sum == wanted;
    };
    Palette palette = {};
    make_palette(expected.screen, palette);
    check("the colors", checksum(palette, sizeof palette), expected.colors);
    for (size_t i = 0; i < std::size(kSizes); ++i) {
        const Size size = kSizes[i];
        const std::string name = std::to_string(size.width) + "x" + std::to_string(size.height);
        const size_t scene = scene_dots(size);
        std::string text;
        for (uint32_t tick : kTurns) text += draw(expected.screen, size, tick).dots.substr(scene);
        const Picture picture = draw(expected.screen, size);
        check("the scene of " + name, checksum(picture.dots.data(), scene), expected.parts[i][0]);
        check("the text of " + name, checksum(text.data(), text.size()), expected.parts[i][1]);
        if (!right) save(picture, palette, std::string(expected.name) + "-" + name);
    }
    return right;
}

void test_the_pictures_stay_as_they_are() {
    const Expected all[] = {
        {"day", day(), 0x6054566B,
         {{0x0746B325, 0x683D988D}, {0xDDDE36AB, 0xE614B9CD}, {0x95DA053F, 0xE7BB0141}, {0x8EC07FB3, 0x3391C601}}},
        {"evening", evening(), 0x09A944B2,
         {{0x11F724BC, 0x38ECBE2D}, {0x1088F9F1, 0x8A57488D}, {0xC8DB034A, 0xC7DB77F5}, {0xA48A7EBF, 0x024EDC75}}},
        {"night", night(), 0x3BF39CD7,
         {{0xB9E58705, 0xC3517B75}, {0xE7850A08, 0x63558225}, {0x1C564957, 0xA993729D}, {0xDFF04859, 0x27FF362D}}},
        {"problem", problem(), 0x6054566B,
         {{0x3F98F819, 0x6E29899D}, {0xD319095B, 0x147256AD}, {0x7F590886, 0xE9DFFD37}, {0x9CCC2255, 0x0203E227}}},
        {"offline", offline(), 0x0EB8319F,
         {{0x740930E5, 0x90D318D5}, {0x1E3A4197, 0xFDDFFDB5}, {0xAAD03F18, 0xB8072265}, {0x42C73159, 0x42E242A5}}},
        {"starting", waiting(""), 0x6054566B,
         {{0x640C55B3, 0x41E6DF05}, {0xC15A7931, 0x5C485BE5}, {0x205DDC69, 0x1F07C7D5}, {0xF2042369, 0xCA9FFE15}}},
    };
    EXPECT(std::count_if(std::begin(all), std::end(all), is_as_expected) == static_cast<long>(std::size(all)));
}

/// What is read from the history, at noon and at midnight in Los Angeles in summer.
constexpr Time kNoon = 1'782'846'000, kMidnight = kNoon + 12 * 3600;

struct House {
    FakeHistory history;
    PollStatus polls;
    const TimeZone& zone = *TimeZone::find("America/Los_Angeles");

    House() {
        history.reading.emplace();
        history.reading->polled = kNoon;
        history.reading->site.solar_kw = 5 * kOne;
        history.reading->site.home_kw = -kOne / 4;
        history.reading->site.grid_kw = -3 * kOne;
        history.hourly.solar = kOne;
    }
    Screen at(Time now, bool time_is_known = true) const {
        return read_screen({history, zone, polls, {}, now}, time_is_known, "192.168.1.9");
    }
};

void test_a_current_reading() {
    const House house;
    const Screen screen = house.at(kNoon + 60);
    EXPECT(screen.state == State::kProducing && !screen.night && screen.sky_percent > 40 && screen.sky_percent < 60);
    EXPECT(screen.solar_kw == 5 * kOne && screen.home_kw == -kOne / 4 && screen.grid_kw == -3 * kOne);
    EXPECT(screen.today_kwh == 24 * kOne && screen.problems == 0);
}

void test_old_numbers_are_never_shown_as_current() {
    House house;
    const auto shows_no_numbers = [](const Screen& screen) {
        return !screen.solar_kw && !screen.home_kw && !screen.grid_kw && !screen.today_kwh;
    };
    EXPECT(house.at(kNoon + 20 * 60).state == State::kProducing);
    const Screen silent = house.at(kNoon + 20 * 60 + 1);
    EXPECT(silent.state == State::kOffline && shows_no_numbers(silent) && silent.note.view() == "12:00 PM");
    EXPECT(house.at(kNoon + 2 * kDaySeconds).note.view() == "JUN 30");

    const Screen after_a_power_cut = house.at(kNoon + 60, false);
    EXPECT(after_a_power_cut.state == State::kWaiting && shows_no_numbers(after_a_power_cut));
    EXPECT(after_a_power_cut.note.view() == "192.168.1.9" && !after_a_power_cut.night);

    house.history.reading.reset();
    EXPECT(house.at(kNoon).state == State::kWaiting && house.at(kNoon).note.view() == "192.168.1.9");
    EXPECT(house.at(kMidnight).night);
}

void test_night() {
    House house;
    house.history.reading->polled = kMidnight;
    house.history.reading->site.solar_kw = -kOne / 100;
    const Screen screen = house.at(kMidnight);
    EXPECT(screen.state == State::kResting && screen.night && screen.solar_kw == 0);
    EXPECT(screen.sky_percent > 35 && screen.sky_percent < 50);

    const Time late = kNoon + 9 * kHourSeconds;
    house.history.reading->polled = late;
    EXPECT(house.at(late).night);
    house.history.reading->site.solar_kw = kOne / 10;
    EXPECT(!house.at(late).night && house.at(late).sky_percent == 100);
}

void test_clouds_and_problems() {
    House house;
    PanelInfo panel;
    panel.last.measured = kNoon;
    panel.last.power_kw = kOne / 4;
    std::vector<std::string> serials;
    for (char c = 'A'; c < 'U'; ++c) serials.push_back(std::string("E0012214") + c);
    for (const std::string& serial : serials) {
        panel.serial = serial;
        house.history.panels.push_back(panel);
        ++panel.id;
    }
    EXPECT(house.at(kNoon).clouds == 1 && house.at(kNoon).problems == 0);
    house.history.reading->site.solar_kw = 2 * kOne;
    EXPECT(house.at(kNoon).clouds == 2);
    house.history.reading->site.solar_kw = kOne;
    EXPECT(house.at(kNoon).clouds == 3);
    house.history.panels[3].last.measured = house.history.panels[7].last.measured = kNoon - 3 * kDaySeconds;
    EXPECT(house.at(kNoon).problems == 2);
}

}

int main() {
    test_what_is_written();
    test_long_numbers_fit();
    test_missing_values();
    test_the_sun_and_the_moon_cross_the_sky();
    test_the_picture_moves();
    test_pieces_make_the_whole_picture();
    test_the_pictures_stay_as_they_are();
    test_a_current_reading();
    test_old_numbers_are_never_shown_as_current();
    test_night();
    test_clouds_and_problems();
}
