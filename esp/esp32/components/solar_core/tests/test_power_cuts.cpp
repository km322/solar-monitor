#include <atomic>
#include <set>
#include <string>
#include <thread>

#include "expect.hpp"
#include "made_history.hpp"
#include "sim_flash.hpp"
#include "solar/history_store.hpp"

using namespace solar;

namespace {

constexpr size_t kFlashSectors = 24;
constexpr Date kFirst{2026, 10, 31};
const Time kWrongFrom = minutes_into({2026, 11, 1}, 13 * 60);
const Time kWrongTo = kWrongFrom + 2 * 3600;

/// Two and a half days with a clock change, an outage and bad reads over midnight, and a panel that comes
/// later. With `wrong_clock`, all times are 40 days ahead from kWrongFrom to kWrongTo.
std::vector<Poll> history(bool wrong_clock) {
    MadeHouse house(6);
    const auto minute = [](int day, int hour, int minutes) {
        return minutes_into(add_days(kFirst, day), hour * 60 + minutes);
    };
    std::vector<Poll> polls;
    for (Poll& poll : house.polls(minute(0, 10, 0), minute(3, 8, 0), 1200)) {
        const auto between = [&poll](Time from, Time to) { return from <= poll.time && poll.time < to; };
        if (between(minute(1, 23, 50), minute(2, 4, 0))) continue;
        Readings& readings = poll.readings;
        if (between(minute(0, 23, 30), minute(1, 0, 50))) {
            readings.live.solar_kwh = readings.live.home_kwh = readings.live.grid_kwh = 0;
        }
        if (poll.time < minute(1, 12, 0) && readings.panel_count == 6) readings.panel_count = 5;
        if (between(minute(2, 11, 0), minute(2, 12, 0))) readings.panels[1].lifetime_kwh = 0;
        if (wrong_clock && between(kWrongFrom, kWrongTo)) {
            constexpr Time kAhead = 40 * 86400;
            poll.time += kAhead;
            *readings.live.time += kAhead;
            for (int i = 0; i < readings.panel_count; ++i) *readings.panels[i].measured += kAhead;
        }
        polls.push_back(poll);
    }
    return polls;
}

/// Everything a finished run knows.
std::string answers(const HistoryStore& store) {
    std::string text;
    Time after = 0;
    while (const DayRecord* day = store.next_day(after)) {
        uint8_t bytes[1024];
        const size_t size = encode_day(*day, bytes, sizeof bytes);
        EXPECT(size > 0);
        text.append(reinterpret_cast<const char*>(bytes), size);
    }
    for (int i = 0; i < store.panel_count(); ++i) {
        const PanelInfo panel = store.panel(i);
        text += std::string(panel.serial) + " " + std::to_string(panel.last.measured) + "\n";
    }
    if (const auto below = store.home_below_zero(0)) {
        text += std::to_string(below->count) + " below zero until " + std::to_string(below->last) + "\n";
    }
    return text + std::to_string(store.newest());
}

struct Cut {
    int operation = 0;
    int damage = 0;
    int again = 0;  ///< after the restart, the second cut
};

/// Stores the polls, restarting after each cut. `doubtful` gets the polls that were being stored.
std::string run(const std::vector<Poll>& polls, const Cut& cut, std::set<size_t>& doubtful,
                const std::set<size_t>& left_out = {}, int* operations = nullptr) {
    SimFlash flash(kFlashSectors);
    flash.cut_at(cut.operation, cut.damage);
    int again = cut.again;
    size_t next = 0;
    while (true) {
        HistoryStore store(flash, los_angeles());
        store.open();
        while (flash.powered() && next < polls.size()) {
            const Poll& poll = polls[next];
            if (!left_out.count(next)) {
                if (store.newest() > poll.time + 600) store.drop_after(poll.time);
                if (flash.powered()) store.add(poll.time, poll.readings);
                if (!flash.powered()) doubtful.insert(next);
            }
            ++next;
        }
        if (operations) *operations = flash.operations();
        if (flash.powered()) return answers(store);
        flash.power_on();
        flash.cut_at(again, cut.damage);
        again = 0;
    }
}

bool explained(const std::vector<Poll>& polls, const std::string& whole, const Cut& cut) {
    std::set<size_t> doubtful;
    const std::string got = run(polls, cut, doubtful);
    if (got == whole) return true;
    EXPECT(doubtful.size() <= (cut.again ? 2 : 1));
    std::set<size_t> none;
    for (size_t poll : doubtful) {
        if (got == run(polls, {}, none, {poll})) return true;
    }
    return got == run(polls, {}, none, doubtful);
}

void test_cuts(bool wrong_clock) {
    const std::vector<Poll> polls = history(wrong_clock);
    std::set<size_t> none;
    int operations = 0;
    const std::string whole = run(polls, {}, none, {}, &operations);
    if (wrong_clock) {
        const std::vector<Poll> right = history(false);
        std::set<size_t> dropped;
        for (size_t i = 0; i < right.size(); ++i) {
            if (right[i].time >= kWrongFrom && right[i].time < kWrongTo) dropped.insert(i);
        }
        EXPECT(whole == run(right, {}, none, dropped));
    }
    std::vector<Cut> cuts;
    for (int operation = 1; operation <= operations; ++operation) {
        for (int damage = 0; damage < SimFlash::kDamageKinds; ++damage) {
            cuts.push_back({operation, damage, 0});
            if ((operation + damage) % 5 == 0) cuts.push_back({operation, damage, 1 + operation % 7});
        }
    }
    std::atomic<size_t> next = 0;
    std::vector<std::thread> workers(std::max(2u, std::thread::hardware_concurrency()));
    for (std::thread& worker : workers) {
        worker = std::thread([&] {
            for (size_t i = next++; i < cuts.size(); i = next++) {
                const Cut& cut = cuts[i];
                if (explained(polls, whole, cut)) continue;
                std::fprintf(stderr, "wrong clock %d: cut at %d, damage %d, again after %d\n", wrong_clock,
                             cut.operation, cut.damage, cut.again);
                std::exit(1);
            }
        });
    }
    for (std::thread& worker : workers) worker.join();
    std::printf("%zu polls, %d writes and erases, %zu runs with a cut\n", polls.size(), operations,
                cuts.size());
}

std::string start(SimFlash& flash) {
    flash.power_on();
    HistoryStore store(flash, los_angeles());
    store.open();
    return answers(store);
}

/// The first start after the partition became smaller: whenever the power goes, the next one does all of it.
void test_cuts_while_the_readings_move() {
    SimFlash former = former_flash({4, 21, 15});
    {
        HistoryStore store(former, los_angeles());
        store.open();
        for (Poll& poll : MadeHouse(6).polls(minutes_into(kFirst, 0), minutes_into(add_days(kFirst, 4), 0))) {
            if (poll.time > minutes_into(add_days(kFirst, 3), 0)) poll.readings.live.home_kw = -200'000;
            EXPECT(store.add(poll.time, poll.readings) == ReadingStore::Added::kStored);
        }
    }
    former.shrink(16);
    SimFlash moved = former;
    const std::string whole = start(moved);
    const int operations = moved.operations() - former.operations();
    EXPECT(start(moved) == whole && moved.operations() - former.operations() == operations);
    for (int operation = 1; operation <= operations; ++operation) {
        for (int damage = 0; damage < SimFlash::kDamageKinds; ++damage) {
            SimFlash flash = former;
            flash.cut_at(operation, damage);
            start(flash);
            EXPECT(!flash.powered());
            flash.cut_at(operation * 7 % operations + 1, damage);
            start(flash);
            EXPECT(start(flash) == whole);
        }
    }
    std::printf("moving the readings: %d writes and erases, each cut in %d ways\n", operations, SimFlash::kDamageKinds);
}

}

int main() {
    test_cuts(false);
    test_cuts(true);
    test_cuts_while_the_readings_move();
}
