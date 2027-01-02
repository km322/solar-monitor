#include "solar/sector_log.hpp"

#include <algorithm>
#include <cstring>

#include "bytes.hpp"

namespace solar {
namespace {

constexpr uint8_t kErased = 0xFF;
constexpr size_t kCheckedHeaderBytes = 12;
constexpr size_t kWithdrawnByte = 3;

/// What a record with a payload of this size takes up in its sector.
uint32_t stored_bytes(size_t size) {
    return static_cast<uint32_t>(SectorLog::kRecordHeaderBytes + ((size + 3) & ~size_t{3}));
}

uint32_t end_of(const SectorLog::Record& record) { return record.offset + stored_bytes(record.size); }

uint32_t read_u32(const uint8_t* bytes) { return static_cast<uint32_t>(ByteReader(bytes, 4).fixed(4)); }

uint32_t record_crc(const uint8_t* header, const void* payload, size_t size) {
    return crc32(payload, size, crc32(header, kWithdrawnByte));
}

size_t whole_record_size(const uint8_t* record, size_t room) {
    if (room < SectorLog::kRecordHeaderBytes) return 0;
    const size_t size = record[0] | record[1] << 8;
    if (size == 0 || record[2] != 0 || size > room - SectorLog::kRecordHeaderBytes) return 0;
    const uint8_t* payload = record + SectorLog::kRecordHeaderBytes;
    return record_crc(record, payload, size) == read_u32(record + 4) ? size : 0;
}

bool is_erased(const uint8_t* bytes, size_t size) {
    return std::all_of(bytes, bytes + size, [](uint8_t byte) { return byte == kErased; });
}

}

uint32_t crc32(const void* bytes, size_t length, uint32_t start) {
    constexpr uint32_t kNibbles[] = {0x00000000, 0x1DB71064, 0x3B6E20C8, 0x26D930AC, 0x76DC4190, 0x6B6B51F4,
                                     0x4DB26158, 0x5005713C, 0xEDB88320, 0xF00F9344, 0xD6D6A3E8, 0xCB61B38C,
                                     0x9B64C2B0, 0x86D3D2D4, 0xA00AE278, 0xBDBDF21C};
    uint32_t crc = ~start;
    const auto* byte = static_cast<const uint8_t*>(bytes);
    for (const uint8_t* end = byte + length; byte < end; ++byte) {
        crc = kNibbles[(crc ^ *byte) & 15] ^ (crc >> 4);
        crc = kNibbles[(crc ^ (*byte >> 4)) & 15] ^ (crc >> 4);
    }
    return ~crc;
}

void SectorLog::open(uint32_t first, uint32_t sectors) {
    first_sector_ = first;
    sectors_ = sectors;
    newest_ = 0;
    end_ = 0;
    for (uint32_t i = 0; i < sectors_; ++i) {
        const uint32_t sequence = read_u32(flash_.data() + (first_sector_ + i) * kSectorBytes + 4);
        const bool possible = sequence > newest_ && sequence < UINT32_MAX && (sequence - 1) % sectors_ == i;
        if (possible && sector(sequence)) newest_ = sequence;
    }
    Record record;
    for (uint32_t i = 0; newest_ && !find(newest_, kSectorHeaderBytes, false, newest_, record); ++i) {
        if (i == sectors_) return;
        --newest_;
    }
    if (!newest_ || record.version != version_) return;
    const uint8_t* bytes = sector(newest_);
    uint32_t end = kSectorHeaderBytes;
    while (const size_t size = whole_record_size(bytes + end, kSectorBytes - end)) {
        if (bytes[end + kWithdrawnByte] != kErased) return;
        end += stored_bytes(size);
    }
    if (is_erased(bytes + end, kSectorBytes - end)) end_ = end;
}

bool SectorLog::fits(size_t size) const {
    return end_ && end_ + stored_bytes(size) <= kSectorBytes;
}

bool SectorLog::append(uint32_t time, const void* payload, size_t size) {
    if (!fits(size) && !start_sector(time)) return false;
    uint8_t header[kRecordHeaderBytes];
    ByteWriter writer(header, sizeof header);
    writer.fixed(size, 2);
    writer.fixed(0, 1);
    writer.fixed(kErased, 1);
    writer.fixed(record_crc(header, payload, size), 4);
    const uint32_t at = end_;
    const uint32_t offset = base(newest_) + at;
    end_ = 0;
    if (!flash_.write(offset, header, sizeof header) ||
        !flash_.write(offset + kRecordHeaderBytes, payload, size) ||
        std::memcmp(flash_.data() + offset, header, sizeof header) != 0 ||
        std::memcmp(flash_.data() + offset + kRecordHeaderBytes, payload, size) != 0) {
        return false;
    }
    end_ = at + stored_bytes(size);
    return true;
}

bool SectorLog::take_over(const SectorLog& former) {
    uint8_t piece[256];
    const uint32_t newest = former.newest_;
    for (uint32_t sequence = newest > sectors_ ? newest - sectors_ + 1 : 1; sequence <= newest; ++sequence) {
        if (!former.sector(sequence)) continue;
        if (!flash_.erase_sector(base(sequence))) return false;
        for (uint32_t at = 0; at < kSectorBytes; at += sizeof piece) {
            std::memcpy(piece, flash_.data() + former.base(sequence) + at, sizeof piece);
            if (!flash_.write(base(sequence) + at, piece, sizeof piece)) return false;
        }
    }
    open(first_sector_, sectors_);
    return true;
}

bool SectorLog::withdraw_from(const Record& first) {
    end_ = 0;
    for (uint32_t sequence = newest_; sequence >= first.sequence; --sequence) {
        uint16_t offsets[kSectorBytes / (kRecordHeaderBytes + 4)];
        int count = 0;
        uint32_t offset = sequence == first.sequence ? first.offset : kSectorHeaderBytes;
        for (Record record; find(sequence, offset, false, sequence, record); offset = end_of(record)) {
            offsets[count++] = static_cast<uint16_t>(record.offset);
        }
        while (count > 0) {
            const uint8_t gone = 0;
            if (!flash_.write(base(sequence) + offsets[--count] + kWithdrawnByte, &gone, 1)) return false;
        }
    }
    return true;
}

bool SectorLog::first(Record& record) const {
    return find(oldest(), kSectorHeaderBytes, false, newest_, record);
}

bool SectorLog::next(Record& record) const {
    return find(record.sequence, end_of(record), record.after_damage, newest_, record);
}

bool SectorLog::seek(uint32_t time, Record& record) const {
    for (uint32_t sequence = newest_; sequence >= oldest(); --sequence) {
        const uint8_t* bytes = sector(sequence);
        if (bytes && read_u32(bytes + 8) <= time &&
            find(sequence, kSectorHeaderBytes, false, sequence, record)) {
            return true;
        }
    }
    return first(record);
}

uint32_t SectorLog::base(uint32_t sequence) const {
    return static_cast<uint32_t>((first_sector_ + (sequence - 1) % sectors_) * kSectorBytes);
}

const uint8_t* SectorLog::sector(uint32_t sequence) const {
    const uint8_t* bytes = flash_.data() + base(sequence);
    const bool valid = bytes[0] == 'S' && bytes[1] == static_cast<uint8_t>(kind_) &&
                       read_u32(bytes + 4) == sequence &&
                       read_u32(bytes + kCheckedHeaderBytes) == crc32(bytes, kCheckedHeaderBytes);
    return valid ? bytes : nullptr;
}

bool SectorLog::find(uint32_t sequence, uint32_t offset, bool damaged, uint32_t last, Record& record) const {
    for (; sequence <= last; ++sequence, offset = kSectorHeaderBytes, damaged = false) {
        const uint8_t* bytes = sector(sequence);
        while (bytes && offset < kSectorBytes) {
            const size_t size = whole_record_size(bytes + offset, kSectorBytes - offset);
            if (size == 0) {
                damaged = true;
                offset += 4;
            } else if (bytes[offset + kWithdrawnByte] != kErased) {
                offset += stored_bytes(size);
            } else {
                record = {bytes + offset + kRecordHeaderBytes,
                          size,
                          bytes[2],
                          offset == kSectorHeaderBytes,
                          damaged,
                          sequence,
                          offset};
                return true;
            }
        }
    }
    return false;
}

bool SectorLog::start_sector(uint32_t time) {
    if (sectors_ == 0) return false;
    const uint32_t sequence = newest_ + 1;
    uint8_t header[kSectorHeaderBytes];
    ByteWriter writer(header, sizeof header);
    writer.fixed('S', 1);
    writer.fixed(static_cast<uint8_t>(kind_), 1);
    writer.fixed(version_, 1);
    writer.fixed(kErased, 1);
    writer.fixed(sequence, 4);
    writer.fixed(time, 4);
    writer.fixed(crc32(header, kCheckedHeaderBytes), 4);
    end_ = 0;
    newest_ = sequence;
    if (!flash_.erase_sector(base(sequence)) || !flash_.write(base(sequence), header, sizeof header) ||
        !sector(sequence)) {
        return false;
    }
    end_ = kSectorHeaderBytes;
    return true;
}

}
