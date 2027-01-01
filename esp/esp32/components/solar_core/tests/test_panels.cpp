#include "solar/panels.hpp"

#include <string>

#include "expect.hpp"
#include "fake_history.hpp"

using namespace solar;

namespace {

constexpr Time kNow = 1'800'000'000;

void add_panel(FakeHistory& history, const char* serial, Time first_seen, Time measured) {
    PanelInfo panel;
    panel.id = static_cast<uint8_t>(history.panels.size());
    panel.serial = serial;
    panel.first_seen = first_seen;
    panel.last.measured = static_cast<uint32_t>(measured);
    history.panels.push_back(panel);
}

void test_numbers_by_first_seen() {
    FakeHistory history;
    add_panel(history, "A", kNow - 50, kNow);
    add_panel(history, "B", kNow - 100, kNow);
    add_panel(history, "C", kNow - 100, kNow);
    const PanelNumbers numbers(history);
    EXPECT(numbers.count() == 3);
    EXPECT(numbers.number(0) == 3 && numbers.number(1) == 1 && numbers.number(2) == 2);
}

void test_a_replacement_takes_the_number_after_a_day() {
    for (const bool a_day_over : {false, true}) {
        FakeHistory history;
        add_panel(history, "A", 1, kNow - kDaySeconds - a_day_over);
        add_panel(history, "B", 2, kNow);
        add_panel(history, "C", kNow - 3600, kNow);
        const PanelNumbers numbers(history);
        EXPECT(numbers.count() == (a_day_over ? 2 : 3));
        EXPECT(numbers.number(0) == (a_day_over ? 0 : 1));
        EXPECT(numbers.number(2) == (a_day_over ? 1 : 3));
    }
}

void test_of_two_silent_panels_the_last_one_heard_was_replaced() {
    FakeHistory history;
    add_panel(history, "A", 1, kNow - 90 * kDaySeconds);
    add_panel(history, "B", 2, kNow - 5 * kDaySeconds);
    add_panel(history, "C", kNow - 4 * kDaySeconds, kNow);
    const PanelNumbers numbers(history);
    EXPECT(numbers.number(0) == 1 && numbers.number(1) == 0 && numbers.number(2) == 2);
}

void test_numbers_from_the_roof_drawing() {
    FakeHistory history;
    add_panel(history, "A", 1, kNow);
    add_panel(history, "B", 2, kNow - 5 * kDaySeconds);
    add_panel(history, "C", 3, kNow);
    add_panel(history, "D", kNow - kDaySeconds, kNow);
    struct Order {
        const char* serials;
        int a, c, d;
    };
    for (const Order& order : {Order{"", 1, 3, 2}, Order{R"("C")", 2, 1, 3}, Order{R"("D", "C")", 3, 2, 1},
                               Order{R"("gone", "\u0042", "D", "C")", 3, 2, 1}}) {
        const std::string roof = R"({"layout": {"numbers": [)" + std::string(order.serials) + R"(], "sections": []}})";
        const PanelNumbers numbers(history, roof);
        EXPECT(numbers.count() == 3 && numbers.number(1) == 0);
        EXPECT(numbers.number(0) == order.a && numbers.number(2) == order.c && numbers.number(3) == order.d);
    }
}

struct Case {
    bool site_fresh = true;
    bool producing = true;
    int running_for = 4 * 3600;
    int silent_for = 0;
    Micro power = 200'000;
    std::optional<Micro> today = kOne;
    bool made_energy = true;
    PanelStatus expected;
};

void test_status() {
    using S = PanelStatus;
    const Case cases[] = {
        {false, true, 14'400, 0, 200'000, kOne, false, S::kUnknown},
        {true, false, 14'400, 0, 0, 0, false, S::kResting},
        {true, true, 14'400, 0, 200'000, kOne, true, S::kGreen},
        {true, true, 14'400, 48 * 3600, 0, 0, true, S::kGrey},
        {true, true, 14'400, 48 * 3600 + 1, 0, 0, true, S::kOrange},
        {true, true, 3'599, 15 * 60 + 1, 0, 0, true, S::kWaking},
        {true, true, 3'599, 15 * 60, 0, 0, true, S::kGreen},
        {true, true, 3'599, 0, 0, 0, false, S::kRed},
        {true, true, 3'600, 15 * 60 + 1, 0, 0, false, S::kGrey},
        {true, true, 14'400, 0, kIdleKw, kOne, true, S::kGrey},
        {true, true, 14'400, 0, kIdleKw, kOne, false, S::kRed},
        {true, true, 14'400, 0, 200'000, kNoEnergyKwh, true, S::kGrey},
        {true, true, 14'400, 0, 200'000, std::nullopt, false, S::kGreen},
    };
    for (const Case& c : cases) {
        Fleet fleet;
        fleet.now = fleet.newest = kNow;
        fleet.site_fresh = c.site_fresh;
        fleet.producing = c.producing;
        fleet.producing_since = kNow - c.running_for;
        fleet.peers_producing = fleet.peers_made_energy = true;
        PanelInfo panel;
        panel.last.measured = static_cast<uint32_t>(kNow - c.silent_for);
        panel.last.power_kw = static_cast<int32_t>(c.power);
        panel.made_energy = c.made_energy;
        EXPECT(panel_status(panel, fleet, c.today) == c.expected);
    }
}

}

int main() {
    test_numbers_by_first_seen();
    test_a_replacement_takes_the_number_after_a_day();
    test_of_two_silent_panels_the_last_one_heard_was_replaced();
    test_numbers_from_the_roof_drawing();
    test_status();
}
