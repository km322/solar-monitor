#pragma once

#include "solar/flash.hpp"

namespace solar {

enum class LogKind : uint8_t { kState = 'S', kDays = 'D', kReadings = 'R' };

/// An append-only log in a ring of flash sectors. DESIGN.md section 2 has the bytes.
class SectorLog {
   public:
    static constexpr size_t kSectorHeaderBytes = 16;
    static constexpr size_t kRecordHeaderBytes = 8;
    static constexpr size_t kMaxPayload = kSectorBytes - kSectorHeaderBytes - kRecordHeaderBytes;

    /// A record, read in place: valid until its sector is erased, so only while the lock is held.
    struct Record {
        const uint8_t* payload = nullptr;
        size_t size = 0;
        uint8_t version = 0;  ///< of its sector's format
        bool first_in_sector = false;
        bool after_damage = false;  ///< something unreadable comes before it in its sector
        uint32_t sequence = 0;      ///< the sector's number
        uint32_t offset = 0;        ///< in the sector
    };

    SectorLog(Flash& flash, LogKind kind, uint8_t version) : flash_(flash), kind_(kind), version_(version) {}

    /// Finds the end of the log in `sectors` sectors from sector `first` on.
    void open(uint32_t first, uint32_t sectors);

    /// A payload of this size still goes into the sector being filled. If not, code it again without differences from
    /// the record before, after end_sector().
    bool fits(size_t size) const;

    /// Makes the next record start a new sector.
    void end_sector() { end_ = 0; }

    /// Writes one record and reads it back. After a failure the next one starts a new sector: code the payload again
    /// for it. `time` is what seek() looks for.
    bool append(uint32_t time, const void* payload, size_t size);

    /// Copies the newest sectors of this log from where it was before, in place of all that is here. Both keep their
    /// sequence numbers. After a failure or a power cut, do it again.
    bool take_over(const SectorLog& former);

    /// Makes readers skip `first` and every record after it. Newest first, so a cut leaves no hole.
    bool withdraw_from(const Record& first);

    /// Oldest first, without withdrawn and damaged records.
    bool first(Record& record) const;
    bool next(Record& record) const;

    /// The first record of the newest sector that starts at or before `time`, else the oldest record.
    bool seek(uint32_t time, Record& record) const;

   private:
    uint32_t oldest() const { return newest_ >= sectors_ ? newest_ - sectors_ + 1 : 1; }
    uint32_t base(uint32_t sequence) const;
    const uint8_t* sector(uint32_t sequence) const;
    bool find(uint32_t sequence, uint32_t offset, bool damaged, uint32_t last, Record& record) const;
    bool start_sector(uint32_t time);

    Flash& flash_;
    LogKind kind_;
    uint8_t version_;
    uint32_t first_sector_ = 0;
    uint32_t sectors_ = 0;
    uint32_t newest_ = 0;  ///< sequence number, 0 = none
    uint32_t end_ = 0;     ///< where the next record goes in the newest sector, 0 = in a new sector
};

}
