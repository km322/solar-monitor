#pragma once

#include <optional>

#include "solar/pge_hours.hpp"
#include "solar/types.hpp"

namespace solar {

/// One of Opower's meter readings: an hour, or a quarter of one.
struct PgeRead {
    Time start = 0;
    Time end = 0;
    /// Bought minus sold.
    std::optional<Micro> net;
    /// Not all of its numbers are 0 or missing. The last ones without are usually not published yet.
    bool has_data = false;
    /// It says what was bought and what was sold.
    bool has_registers = false;
};

/// Adds PG&E's readings up into clock hours while they arrive, as opower and the Python app do with the whole list: an
/// hour counts only when readings cover all of it, and the last readings without data don't count.
class PgeReads {
   public:
    explicit PgeReads(Time now) { hours_.begin(now); }

    /// Another list follows. Only its readings from `from` on count, each added to what is here.
    void begin_list(Time from = 0);
    /// Lists come in batches, the newest first and each in order of time. One can repeat the first of the batch before.
    void begin_batch();
    void add(const PgeRead& read);
    bool batch_is_empty() const { return batch_reads_ == 0; }
    void end_batch() { commit(); }

    /// Leaves out the last readings without data.
    void trim();
    /// Takes the newest list back.
    void undo_list();

    /// The end of the last reading, and of the last one with data; 0 = none.
    Time end() const { return end_; }
    Time data_end() const { return data_end_; }
    /// The readings from here to end() have no data.
    Time empty_from() const { return data_end_ ? data_end_ : earliest_; }

    /// What the meter's registers counted in an hour: those for energy bought or sold.
    void add_register(Time start, Time end, bool sold, std::optional<Micro> kwh);
    /// Hours count as with data when both registers have a number and not both are 0. Without `good`, forgets them.
    void end_registers(bool good);

    PgeHours& hours() { return hours_; }

   private:
    struct Sum {
        Time start = 0;
        Micro net = 0;
        Time seconds = 0;
        bool known = true;
    };
    void commit();

    PgeHours hours_;
    uint8_t marks_[PgeHours::kCount] = {};
    Sum sum_;
    /// The hour of the last reading with data, up to that reading.
    Sum data_sum_;
    Time data_end_ = 0;
    Time end_ = 0;
    /// The last two as they were before the newest list.
    Sum old_sum_;
    Time old_end_ = 0;
    Time from_ = 0;
    Time known_from_ = 0;
    Time earliest_ = 0;
    int batch_reads_ = 0;
};

}
