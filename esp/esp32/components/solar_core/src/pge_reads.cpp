#include "solar/pge_reads.hpp"

#include <algorithm>
#include <iterator>
#include <limits>

namespace solar {
namespace {

constexpr uint8_t kOneHour = 1;
constexpr uint8_t kBoughtKnown = 2;
constexpr uint8_t kBoughtSome = 4;
constexpr int kSoldShift = 2;
constexpr uint8_t kBothKnown = kBoughtKnown | kBoughtKnown << kSoldShift;
constexpr uint8_t kSome = kBoughtSome | kBoughtSome << kSoldShift;

}

void PgeReads::begin_list(Time from) {
    old_sum_ = data_sum_;
    old_end_ = data_end_;
    from_ = from;
    earliest_ = std::numeric_limits<Time>::max();
}

void PgeReads::begin_batch() {
    known_from_ = earliest_;
    batch_reads_ = 0;
}

void PgeReads::add(const PgeRead& read) {
    ++batch_reads_;
    if (read.start < from_ || read.start >= known_from_) return;
    earliest_ = std::min(earliest_, read.start);
    const Time hour = read.start / kHourSeconds * kHourSeconds;
    if (hour != sum_.start) {
        commit();
        sum_ = old_sum_;
        if (hour != sum_.start) sum_ = Sum{hour};
    }
    sum_.seconds += read.end - read.start;
    sum_.net += read.net.value_or(0);
    sum_.known &= read.net.has_value();
    end_ = std::max(end_, read.end);
    if (read.has_data && read.end > data_end_) {
        data_sum_ = sum_;
        data_end_ = read.end;
    }
    const std::optional<int> index = hours_.index(read.start);
    const bool one_hour = read.start == hour && read.end == hour + kHourSeconds && !read.has_registers;
    if (index) marks_[*index] = one_hour ? kOneHour : 0;
}

void PgeReads::commit() {
    if (sum_.seconds >= kHourSeconds) hours_.set(sum_.start, sum_.known ? std::optional(sum_.net) : std::nullopt);
    sum_ = Sum{};
}

void PgeReads::trim() {
    hours_.clear_from(data_sum_.start);
    std::fill(marks_ + hours_.index(data_sum_.start).value_or(0), std::end(marks_), uint8_t{0});
    sum_ = data_sum_;
    commit();
    end_ = data_end_;
}

void PgeReads::undo_list() {
    data_sum_ = old_sum_;
    data_end_ = old_end_;
    trim();
}

void PgeReads::add_register(Time start, Time end, bool sold, std::optional<Micro> kwh) {
    const std::optional<int> index = hours_.index(start);
    if (!index || start % kHourSeconds || end != start + kHourSeconds) return;
    const int shift = sold ? kSoldShift : 0;
    const int mark = !kwh ? 0 : *kwh ? kBoughtKnown | kBoughtSome : kBoughtKnown;
    marks_[*index] = static_cast<uint8_t>((marks_[*index] & ~((kBoughtKnown | kBoughtSome) << shift)) | mark << shift);
}

void PgeReads::end_registers(bool good) {
    for (int i = PgeHours::kCount - 1; i >= 0; --i) {
        const Time start = hours_.first() + Time{i} * kHourSeconds;
        const bool has_data = marks_[i] & kOneHour && (marks_[i] & kBothKnown) == kBothKnown && marks_[i] & kSome;
        marks_[i] &= kOneHour;
        if (!good || !has_data || start < data_end_ || start >= end_) continue;
        const std::optional<Micro> net = hours_.net(start);
        data_sum_ = {start, net.value_or(0), kHourSeconds, net.has_value()};
        data_end_ = start + kHourSeconds;
    }
}

}
