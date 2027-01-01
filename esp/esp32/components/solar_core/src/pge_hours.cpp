#include "solar/pge_hours.hpp"

#include <algorithm>
#include <cstdlib>

#include "solar/number.hpp"

namespace solar {
namespace {

constexpr Micro kUnit = 100;
constexpr int32_t kEmpty = -0x800000;
constexpr int32_t kUnknown = kEmpty + 1;

}

void PgeHours::begin(Time now) {
    first_hour_ = static_cast<uint32_t>(now / kHourSeconds - kCount + 1);
    for (int i = 0; i < kCount; ++i) put(i, kEmpty);
}

void PgeHours::set(Time start, std::optional<Micro> kwh) {
    const std::optional<int> at = index(start);
    if (!at) return;
    const Micro units = kwh ? divide_rounded(*kwh, kUnit) : kUnknown;
    put(*at, static_cast<int32_t>(std::abs(units) < -Micro{kUnknown} ? units : kUnknown));
}

void PgeHours::clear_from(Time start) {
    for (Time hour = std::max(start, first()); hour < end(); hour += kHourSeconds) put(*index(hour), kEmpty);
}

std::optional<Micro> PgeHours::net(Time start) const {
    const std::optional<int> at = index(start);
    if (!at || code(*at) <= kUnknown) return std::nullopt;
    return code(*at) * kUnit;
}

void PgeHours::add(const PgeHours& older) {
    for (int i = 0; i < kCount; ++i) {
        const std::optional<int> there = older.index(first() + Time{i} * kHourSeconds);
        if (there && code(i) == kEmpty) put(i, older.code(*there));
    }
}

std::optional<int> PgeHours::index(Time start) const {
    if (start < first() || start >= end()) return std::nullopt;
    return static_cast<int>((start - first()) / kHourSeconds);
}

int32_t PgeHours::code(int index) const {
    const uint8_t* const bytes = codes_[index];
    return static_cast<int32_t>(uint32_t{bytes[2]} << 24 | uint32_t{bytes[1]} << 16 | uint32_t{bytes[0]} << 8) >> 8;
}

void PgeHours::put(int index, int32_t code) {
    for (int i = 0; i < 3; ++i) codes_[index][i] = static_cast<uint8_t>(code >> 8 * i);
}

}
