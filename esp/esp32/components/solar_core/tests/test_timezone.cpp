#include <cstdlib>
#include <ctime>

#include "expect.hpp"
#include "solar/timezone.hpp"

using namespace solar;

namespace {

void test_dates() {
    EXPECT(days_from_epoch({1970, 1, 1}) == 0);
    EXPECT(days_from_epoch({2000, 2, 29}) == 11'016);
    for (int32_t days = -800'000; days < 800'000; ++days) EXPECT(days_from_epoch(date_from_days(days)) == days);
    EXPECT(days_in_month(2026, 2) == 28 && days_in_month(2028, 2) == 29 && days_in_month(2100, 2) == 28);
    EXPECT(days_in_month(2026, 12) == 31);
    EXPECT(add_days({2026, 12, 31}, 1) == (Date{2027, 1, 1}));
    EXPECT(add_months({2026, 1, 31}, -1) == (Date{2025, 12, 1}));
    EXPECT(add_months({2026, 11, 5}, 14) == (Date{2028, 1, 1}));
    EXPECT(weekday_name(weekday({2026, 12, 25})) == "Friday");
    EXPECT(weekday_name(weekday({1969, 12, 28})) == "Sunday");
    EXPECT(month_name(1) == "January" && month_name(12) == "December");
    EXPECT(long_date({2026, 9, 30}).view() == "Wednesday, September 30, 2026");
}

void test_iso_dates() {
    EXPECT(to_iso({2026, 11, 5}).view() == "2026-11-05");
    EXPECT(parse_iso_date("2028-02-29") == (Date{2028, 2, 29}));
    for (const char* text : {"", "2026-2-3", "2026-02-29", "2026-13-01", "2026-00-10", "2026-01-00",
                             "0000-01-01", "2026/01/01", "2026-01-011", "+026-01-01", "2026-01-1 "}) {
        EXPECT(!parse_iso_date(text));
    }
}

void test_days_around_the_clock_changes() {
    const TimeZone& zone = *TimeZone::find("America/Los_Angeles");
    const Time spring = zone.midnight({2027, 3, 14});
    const Time autumn = zone.midnight({2027, 11, 7});
    EXPECT(spring == 1'805'011'200 && zone.next_midnight(spring) == spring + 23 * 3600);
    EXPECT(zone.next_midnight(autumn) == autumn + 25 * 3600);
    EXPECT(zone.local(spring + 2 * 3600).hour == 3);
    EXPECT(zone.local(autumn + 3600).hour == 1 && zone.local(autumn + 2 * 3600).hour == 1);
    EXPECT(zone.day_start(autumn + 25 * 3600 - 1) == autumn);
    EXPECT(!TimeZone::find("America/St_Johns"));
}

/// Hour by hour for five years. The computer's own table must be tzdata 2026f or later.
void test_against_the_c_library(const TimeZone& zone) {
    setenv("TZ", zone.name().data(), 1);
    tzset();
    for (std::time_t time = 1'798'200'000; time < 1'956'000'000; time += 3600) {
        const std::tm* expected = std::localtime(&time);
        const LocalTime local = zone.local(time);
        const Date date{static_cast<int16_t>(expected->tm_year + 1900),
                        static_cast<uint8_t>(expected->tm_mon + 1), static_cast<uint8_t>(expected->tm_mday)};
        if (local.date != date || local.hour != expected->tm_hour) {
            std::fprintf(stderr, "%s at %lld\n", zone.name().data(), static_cast<long long>(time));
            std::exit(1);
        }
        const Time midnight = zone.midnight(date);
        EXPECT(midnight == zone.day_start(time) && midnight <= time && zone.next_midnight(time) > time);
        EXPECT(zone.date(midnight) == date && zone.date(midnight - 1) == add_days(date, -1));
    }
}

}

int main() {
    test_dates();
    test_iso_dates();
    test_days_around_the_clock_changes();
    for (int i = 0; i < TimeZone::count(); ++i) test_against_the_c_library(TimeZone::at(i));
}
