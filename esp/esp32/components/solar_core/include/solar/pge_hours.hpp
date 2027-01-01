#pragma once

#include <optional>

#include "solar/types.hpp"

namespace solar {

/// What PG&E's meter counted in each clock hour of the last 60 days: bought minus sold, to a tenth of a Wh. Kept in the
/// flash as it is here.
class PgeHours {
   public:
    static constexpr int kDays = 60;
    static constexpr int kCount = kDays * 24 + 1;

    /// Empty, for the hours up to the one of `now`.
    void begin(Time now);
    Time first() const { return Time{first_hour_} * kHourSeconds; }
    Time end() const { return first() + Time{kCount} * kHourSeconds; }

    /// Which of the kCount hours starts then.
    std::optional<int> index(Time start) const;
    /// Without a value PG&E has the hour, but not its energy. An hour outside of the 60 days is left out.
    void set(Time start, std::optional<Micro> kwh);
    void clear_from(Time start);
    std::optional<Micro> net(Time start) const;
    /// Fills the hours that are empty here.
    void add(const PgeHours& older);

   private:
    int32_t code(int index) const;
    void put(int index, int32_t code);

    uint32_t first_hour_ = 0;
    uint8_t codes_[kCount][3];
};

}
