#include "solar/timezone.hpp"

#include <cstdio>

#include "text.hpp"

namespace solar {
namespace {

constexpr TimeZone kZones[] = {
    {"America/New_York", "Eastern Time (New York)", -5, true},
    {"America/Chicago", "Central Time (Chicago)", -6, true},
    {"America/Denver", "Mountain Time (Denver)", -7, true},
    {"America/Phoenix", "Arizona (Phoenix)", -7, false},
    {"America/Los_Angeles", "Pacific Time (Los Angeles)", -8, true},
    {"America/Anchorage", "Alaska (Anchorage)", -9, true},
    {"America/Adak", "Aleutian Islands (Adak)", -10, true},
    {"Pacific/Honolulu", "Hawaii (Honolulu)", -10, false},
    {"America/Puerto_Rico", "Puerto Rico and Virgin Islands", -4, false},
    {"Pacific/Guam", "Guam and Northern Mariana Islands", 10, false},
    {"Pacific/Pago_Pago", "American Samoa (Pago Pago)", -11, false},
    {"America/Halifax", "Atlantic Canada (Halifax)", -4, true},
    {"America/Toronto", "Ontario and Quebec (Toronto)", -5, true},
    {"America/Winnipeg", "Manitoba (Winnipeg)", -5, false},
    {"America/Regina", "Saskatchewan (Regina)", -6, false},
    {"America/Edmonton", "Alberta (Edmonton)", -6, false},
    {"America/Vancouver", "British Columbia (Vancouver)", -7, false},
    {"America/Whitehorse", "Yukon (Whitehorse)", -7, false},
    {"America/Cancun", "Quintana Roo (Cancun)", -5, false},
    {"America/Matamoros", "Northeastern Mexican border (Matamoros)", -6, true},
    {"America/Mexico_City", "Central Mexico (Mexico City)", -6, false},
    {"America/Ciudad_Juarez", "Ciudad Juarez", -7, true},
    {"America/Hermosillo", "Sonora (Hermosillo)", -7, false},
    {"America/Mazatlan", "Pacific Mexico (Mazatlan)", -7, false},
    {"America/Tijuana", "Baja California (Tijuana)", -8, true},
};

constexpr std::string_view kWeekdays[] = {"Sunday",   "Monday", "Tuesday", "Wednesday",
                                          "Thursday", "Friday", "Saturday"};
constexpr std::string_view kMonths[] = {"January", "February", "March",     "April",   "May",      "June",
                                        "July",    "August",   "September", "October", "November", "December"};

int64_t floor_divide(int64_t a, int64_t b) { return a / b - (a % b < 0); }

int32_t local_days(Time local) { return static_cast<int32_t>(floor_divide(local, kDaySeconds)); }

int weekday_of(int32_t days) { return (days % 7 + 11) % 7; }

Time nth_sunday(int year, int month, int nth) {
    const int32_t first = days_from_epoch({static_cast<int16_t>(year), static_cast<uint8_t>(month), 1});
    return Time{kDaySeconds} * (first + (7 - weekday_of(first)) % 7 + 7 * (nth - 1));
}

}

int32_t days_from_epoch(Date date) {
    const int32_t year = date.year - (date.month <= 2);
    const int32_t era = static_cast<int32_t>(floor_divide(year, 400));
    const int32_t year_of_era = year - era * 400;
    const int32_t day_of_year = (153 * ((date.month + 9) % 12) + 2) / 5 + date.day - 1;
    return era * 146097 + year_of_era * 365 + year_of_era / 4 - year_of_era / 100 + day_of_year - 719468;
}

Date date_from_days(int32_t days) {
    days += 719468;
    const int32_t era = static_cast<int32_t>(floor_divide(days, 146097));
    const int32_t day_of_era = days - era * 146097;
    const int32_t year = (day_of_era - day_of_era / 1460 + day_of_era / 36524 - day_of_era / 146096) / 365;
    const int32_t day_of_year = day_of_era - (365 * year + year / 4 - year / 100);
    const int32_t shifted_month = (5 * day_of_year + 2) / 153;
    const int32_t month = shifted_month < 10 ? shifted_month + 3 : shifted_month - 9;
    return {static_cast<int16_t>(year + era * 400 + (month <= 2)), static_cast<uint8_t>(month),
            static_cast<uint8_t>(day_of_year - (153 * shifted_month + 2) / 5 + 1)};
}

Date add_days(Date date, int days) { return date_from_days(days_from_epoch(date) + days); }

Date add_months(Date date, int months) {
    const int index = date.year * 12 + date.month - 1 + months;
    const int year = static_cast<int>(floor_divide(index, 12));
    return {static_cast<int16_t>(year), static_cast<uint8_t>(index - year * 12 + 1), 1};
}

int days_in_month(int year, int month) {
    const Date first{static_cast<int16_t>(year), static_cast<uint8_t>(month), 1};
    return days_from_epoch(add_months(first, 1)) - days_from_epoch(first);
}

int weekday(Date date) { return weekday_of(days_from_epoch(date)); }

std::string_view weekday_name(int weekday) { return kWeekdays[weekday]; }

std::string_view month_name(int month) { return kMonths[month - 1]; }

DateText to_iso(Date date) {
    char text[] = "0000-00-00";
    const auto put = [&text](int last, int number) {
        for (; number > 0; number /= 10) text[last--] = static_cast<char>('0' + number % 10);
    };
    put(3, date.year);
    put(6, date.month);
    put(9, date.day);
    return DateText(text);
}

Text<48> long_date(Date date) {
    const std::string_view day = weekday_name(weekday(date));
    const std::string_view month = month_name(date.month);
    char text[48];
    std::snprintf(text, sizeof text, "%.*s, %.*s %d, %d", static_cast<int>(day.size()), day.data(),
                  static_cast<int>(month.size()), month.data(), date.day, date.year);
    return Text<48>(text);
}

std::optional<Date> parse_iso_date(std::string_view text) {
    if (text.size() != 10 || text[4] != '-' || text[7] != '-') return std::nullopt;
    const int year = parse_digits(text.substr(0, 4)).value_or(0);
    const int month = parse_digits(text.substr(5, 2)).value_or(0);
    const int day = parse_digits(text.substr(8, 2)).value_or(0);
    if (year < 1 || month < 1 || month > 12 || day < 1 || day > days_in_month(year, month)) return std::nullopt;
    return Date{static_cast<int16_t>(year), static_cast<uint8_t>(month), static_cast<uint8_t>(day)};
}

int TimeZone::count() { return static_cast<int>(std::size(kZones)); }

const TimeZone& TimeZone::at(int index) { return kZones[index]; }

const TimeZone* TimeZone::find(std::string_view name) {
    for (const TimeZone& zone : kZones) {
        if (zone.name_ == name) return &zone;
    }
    return nullptr;
}

int32_t TimeZone::offset(Time time) const {
    const int32_t standard = hours_ * kHourSeconds;
    if (!summer_) return standard;
    const Time local = time + standard;
    const int year = date_from_days(local_days(local)).year;
    const Time summer_start = nth_sunday(year, 3, 2) + 2 * kHourSeconds;
    const Time summer_end = nth_sunday(year, 11, 1) + kHourSeconds;
    const bool summer = local >= summer_start && local < summer_end;
    return summer ? standard + kHourSeconds : standard;
}

LocalTime TimeZone::local(Time time) const {
    const Time local = time + offset(time);
    const int32_t days = local_days(local);
    const auto second = static_cast<int32_t>(local - Time{days} * kDaySeconds);
    return {date_from_days(days), static_cast<uint8_t>(second / kHourSeconds), static_cast<uint8_t>(second / 60 % 60),
            static_cast<uint8_t>(second % 60)};
}

Date TimeZone::date(Time time) const { return date_from_days(local_days(time + offset(time))); }

Time TimeZone::midnight(Date date) const {
    const Time local = Time{days_from_epoch(date)} * kDaySeconds;
    return local - offset(local - hours_ * kHourSeconds);
}

Time TimeZone::day_start(Time time) const { return midnight(date(time)); }

Time TimeZone::next_midnight(Time time) const { return midnight(add_days(date(time), 1)); }

}
