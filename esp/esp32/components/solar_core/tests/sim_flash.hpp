#pragma once

#include <algorithm>
#include <cstring>
#include <random>
#include <vector>

#include "solar/history_store.hpp"

/// Flash in memory that can lose its power in the middle of a write or an erase, as DESIGN.md section 2 says.
class SimFlash final : public solar::Flash {
   public:
    static constexpr int kDamageKinds = 5;

    explicit SimFlash(size_t sectors) : bytes_(sectors * solar::kSectorBytes, 0xFF), size_(bytes_.size()) {}

    const uint8_t* data() const override { return bytes_.data(); }
    size_t size() const override { return size_; }
    size_t readable() const override { return bytes_.size(); }
    /// The partition becomes smaller; what was behind it can still be read.
    void shrink(size_t sectors) { size_ = sectors * solar::kSectorBytes; }

    bool write(size_t offset, const void* bytes, size_t length) override {
        if (!start_operation()) return false;
        const auto* from = static_cast<const uint8_t*>(bytes);
        const size_t done = powered_ ? length : whole_pages(offset, length);
        for (size_t i = 0; i < done; ++i) bytes_[offset + i] &= from[i];
        const size_t page_end = std::min(length, done + kPageBytes - (offset + done) % kPageBytes);
        for (size_t i = done; i < page_end; ++i) bytes_[offset + i] &= from[i] | unfinished_bits();
        return powered_;
    }

    bool erase_sector(size_t offset) override {
        if (!start_operation()) return false;
        for (size_t i = offset; i < offset + solar::kSectorBytes; ++i) {
            if (powered_ || damage_ == 4) bytes_[i] = 0xFF;
            if (powered_) continue;
            if (damage_ == 1) bytes_[i] |= static_cast<uint8_t>(random_());
            if (damage_ == 2) bytes_[i] = 0;
            if (damage_ == 3) bytes_[i] = static_cast<uint8_t>(random_());
        }
        if (offset == worn_) bytes_[offset] = 0;
        return powered_;
    }

    /// The sector at this offset no longer erases cleanly.
    void wear(size_t offset) { worn_ = offset; }
    /// The power goes during the operation of that number from now, 1 being the next. `damage`: 0 to 4.
    void cut_at(int operation, int damage) {
        until_cut_ = operation;
        damage_ = damage;
        random_.seed(static_cast<unsigned>(operation * kDamageKinds + damage));
    }
    /// The board starts again. The next cut must be set anew.
    void power_on() { powered_ = true; }
    bool powered() const { return powered_; }
    int operations() const { return operations_; }
    std::vector<uint8_t>& bytes() { return bytes_; }

   private:
    static constexpr size_t kPageBytes = 256;

    bool start_operation() {
        if (!powered_) return false;
        ++operations_;
        if (until_cut_ > 0 && --until_cut_ == 0) powered_ = false;
        return true;
    }
    size_t whole_pages(size_t offset, size_t length) {
        const size_t pages = (offset % kPageBytes + length + kPageBytes - 1) / kPageBytes;
        const size_t end = random_() % pages * kPageBytes;
        return end > offset % kPageBytes ? end - offset % kPageBytes : 0;
    }
    /// The bits of one byte that the cut left at 1.
    uint8_t unfinished_bits() {
        constexpr unsigned kPercentDone[kDamageKinds] = {0, 2, 50, 98, 100};
        unsigned bits = 0;
        for (int i = 0; i < 8; ++i) bits = bits << 1 | (random_() % 100 >= kPercentDone[damage_]);
        return static_cast<uint8_t>(bits);
    }

    std::vector<uint8_t> bytes_;
    size_t size_;
    size_t worn_ = SIZE_MAX;
    std::minstd_rand random_;
    int until_cut_ = 0;
    int operations_ = 0;
    int damage_ = 0;
    bool powered_ = true;
};

/// What boards had before half of the partition became room for a second firmware: a state with its split of the sectors.
inline SimFlash former_flash(const solar::Layout& layout) {
    SimFlash flash(layout.bytes() / solar::kSectorBytes);
    uint8_t state[solar::kStateBytes] = {};
    const uint16_t split[] = {layout.state, layout.days, layout.readings};
    std::memcpy(state, split, sizeof split);
    solar::SectorLog log(flash, solar::LogKind::kState, solar::kStateVersion);
    log.open(0, layout.state);
    log.append(0, state, sizeof state);
    return flash;
}
