#pragma once

#include <optional>
#include <string_view>

#include "solar/types.hpp"

namespace solar {

struct Date {
    int16_t year = 1970;
    uint8_t month = 1;
    uint8_t day = 1;

    friend bool operator==(Date a, Date b) { return a.year == b.year && a.month == b.month && a.day == b.day; }
    friend bool operator!=(Date a, Date b) { return !(a == b); }
    friend bool operator<(Date a, Date b) {
        if (a.year != b.year) return a.year < b.year;
        return a.month != b.month ? a.month < b.month : a.day < b.day;
    }
};

int32_t days_from_epoch(Date date);
Date date_from_days(int32_t days);
Date add_days(Date date, int days);
/// The first day of the month that many months later.
Date add_months(Date date, int months);
int days_in_month(int year, int month);
/// 0 = Sunday.
int weekday(Date date);
/// "Sunday". The short form is its first three letters, as with month_name().
std::string_view weekday_name(int weekday);
/// "January" for 1.
std::string_view month_name(int month);

using DateText = Text<12>;
/// "2026-11-05".
DateText to_iso(Date date);
/// "Thursday, November 5, 2026".
Text<48> long_date(Date date);
/// YYYY-MM-DD, if it is a real date.
std::optional<Date> parse_iso_date(std::string_view text);

struct LocalTime {
    Date date;
    uint8_t hour = 0;
    uint8_t minute = 0;
    uint8_t second = 0;
};

/// One time zone's rules as of tzdata 2026f, from 2027 on. Only zones with whole-hour offsets are offered, so
/// that local hours are UTC hours too.
class TimeZone {
   public:
    static int count();
    static const TimeZone& at(int index);
    /// By its tzdata name, "America/Los_Angeles"; null if it is not offered.
    static const TimeZone* find(std::string_view name);

    std::string_view name() const { return name_; }
    /// For the setup page: "Pacific Time (Los Angeles)".
    std::string_view label() const { return label_; }

    /// Seconds east of UTC.
    int32_t offset(Time time) const;
    LocalTime local(Time time) const;
    Date date(Time time) const;
    /// The moment the local day starts.
    Time midnight(Date date) const;
    Time day_start(Time time) const;
    /// 23, 24 or 25 hours after day_start(time).
    Time next_midnight(Time time) const;

    constexpr TimeZone(const char* name, const char* label, int8_t hours, bool summer)
        : name_(name), label_(label), hours_(hours), summer_(summer) {}

   private:
    const char* name_;
    const char* label_;
    int8_t hours_;
    bool summer_;
};

}
