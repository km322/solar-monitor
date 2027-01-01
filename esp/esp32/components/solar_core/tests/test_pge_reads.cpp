#include <string>

#include "expect.hpp"
#include "solar/pge_reads.hpp"

using namespace solar;

namespace {

/// The start of an hour.
constexpr Time kNow = 1'794'474'000;
constexpr Time kDay = kNow - kDaySeconds;
constexpr int kQuarter = kHourSeconds / 4;

PgeRead hour_of(Time start, std::optional<Micro> net, bool has_data = true) {
    return {start, start + kHourSeconds, net, has_data, false};
}

/// One line for each of `count` hours from `start`: "-" without an hour.
std::string shown(const PgeHours& hours, Time start, int count) {
    std::string text;
    for (int i = 0; i < count; ++i) {
        const std::optional<Micro> net = hours.net(start + i * kHourSeconds);
        text += net ? std::to_string(*net) + " " : "- ";
    }
    return text;
}

void test_hours() {
    PgeHours hours;
    hours.begin(kNow + 59);
    EXPECT(hours.end() == kNow + kHourSeconds && hours.first() == kNow - PgeHours::kDays * kDaySeconds);
    EXPECT(!hours.index(hours.first() - 1) && !hours.index(hours.end()) && hours.index(hours.end() - 1));
    hours.set(hours.first(), 838'860'600);
    hours.set(hours.first() - kHourSeconds, 1);
    hours.set(kNow, -12'345'678);
    hours.set(kNow - kHourSeconds, 838'860'700);
    hours.set(kDay, 0);
    EXPECT(hours.net(hours.first()) == 838'860'600 && hours.net(kNow) == -12'345'700 && hours.net(kDay) == 0);
    EXPECT(!hours.net(kNow - kHourSeconds));

    PgeHours next;
    next.begin(kNow + kDaySeconds);
    next.set(kDay, 5'000'000);
    next.set(kNow, std::nullopt);
    next.add(hours);
    EXPECT(next.net(kDay) == 5'000'000);
    EXPECT(!next.net(kNow) && !next.net(hours.first()));
    next.clear_from(kDay);
    EXPECT(!next.net(kDay));
}

void test_quarters_become_hours_only_when_all_are_there() {
    PgeReads reads(kNow);
    reads.begin_list();
    reads.begin_batch();
    for (int i = 0; i < 12; ++i) {
        if (i == 5) continue;
        const Time start = kDay + i * kQuarter;
        reads.add({start, start + kQuarter, i == 9 ? std::nullopt : std::optional<Micro>(100'000 * i), true, false});
    }
    reads.end_batch();
    EXPECT(shown(reads.hours(), kDay, 4) == "600000 - - - ");
    EXPECT(reads.end() == kDay + 3 * kHourSeconds && reads.data_end() == reads.end());
}

void test_batches_come_newest_first_and_may_overlap() {
    PgeReads reads(kNow);
    reads.begin_list();
    for (const int first : {3, 0}) {
        reads.begin_batch();
        for (int i = first; i < first + 4; ++i) reads.add(hour_of(kDay + i * kHourSeconds, (first + 1) * kOne));
        reads.end_batch();
        EXPECT(!reads.batch_is_empty());
    }
    EXPECT(shown(reads.hours(), kDay, 8) == "1000000 1000000 1000000 4000000 4000000 4000000 4000000 - ");
}

void test_the_last_zeros_are_not_published_yet() {
    PgeReads reads(kNow);
    reads.begin_list();
    reads.begin_batch();
    for (int i = 0; i < 6; ++i) reads.add(hour_of(kDay + i * kHourSeconds, i == 3 ? kOne : 0, i == 3));
    reads.end_batch();
    reads.trim();
    EXPECT(shown(reads.hours(), kDay, 6) == "0 0 0 1000000 - - ");
    EXPECT(reads.end() == kDay + 4 * kHourSeconds);

    reads.begin_list(reads.data_end());
    reads.begin_batch();
    for (int i = 3; i < 6; ++i) reads.add(hour_of(kDay + i * kHourSeconds, 2 * kOne));
    reads.end_batch();
    EXPECT(shown(reads.hours(), kDay, 6) == "0 0 0 1000000 2000000 2000000 ");
    reads.undo_list();
    EXPECT(shown(reads.hours(), kDay, 6) == "0 0 0 1000000 - - ");
}

void test_registers_tell_a_real_zero_from_a_missing_one() {
    PgeReads reads(kNow);
    reads.begin_list();
    reads.begin_batch();
    for (int i = 0; i < 6; ++i) reads.add(hour_of(kDay + i * kHourSeconds, 0, i == 0));
    reads.end_batch();
    const auto counted = [&](int hour, std::optional<Micro> bought, std::optional<Micro> sold) {
        const Time start = kDay + hour * kHourSeconds;
        reads.add_register(start, start + kHourSeconds, false, bought);
        reads.add_register(start, start + kHourSeconds, true, sold);
    };
    counted(1, 300'000, 300'000);
    counted(2, 0, 0);
    counted(3, 200'000, 200'000);
    counted(4, 200'000, std::nullopt);
    PgeReads forgets = reads;
    reads.end_registers(true);
    reads.trim();
    EXPECT(shown(reads.hours(), kDay, 6) == "0 0 0 0 - - ");
    forgets.end_registers(false);
    forgets.trim();
    EXPECT(shown(forgets.hours(), kDay, 6) == "0 - - - - - ");
}

}

int main() {
    test_hours();
    test_quarters_become_hours_only_when_all_are_there();
    test_batches_come_newest_first_and_may_overlap();
    test_the_last_zeros_are_not_published_yet();
    test_registers_tell_a_real_zero_from_a_missing_one();
}
