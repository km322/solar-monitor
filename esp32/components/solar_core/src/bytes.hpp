#pragma once

#include <cstddef>
#include <cstdint>

namespace solar {

/// Little-endian numbers and the variable-length ones of DESIGN.md section 2 ("uv" and "sv"), into a buffer.
class ByteWriter {
   public:
    ByteWriter(uint8_t* out, size_t room) : out_(out), room_(room) {}

    void fixed(uint64_t value, int bytes) {
        for (int i = 0; i < bytes; ++i) put(static_cast<uint8_t>(value >> (8 * i)));
    }
    void varint(uint64_t value) {
        for (; value > 127; value >>= 7) put(static_cast<uint8_t>(value | 128));
        put(static_cast<uint8_t>(value));
    }
    void signed_varint(int64_t value) {
        varint(static_cast<uint64_t>(value) << 1 ^ static_cast<uint64_t>(value >> 63));
    }
    void bytes(const void* from, size_t size) {
        for (size_t i = 0; i < size; ++i) put(static_cast<const uint8_t*>(from)[i]);
    }
    /// Bytes written; 0 if they did not all fit.
    size_t size() const { return used_ <= room_ ? used_ : 0; }

   private:
    void put(uint8_t byte) {
        if (used_ < room_) out_[used_] = byte;
        ++used_;
    }

    uint8_t* out_;
    size_t room_;
    size_t used_ = 0;
};

/// Reads what ByteWriter wrote. Safe on any bytes: after a failure every number is the lowest one allowed.
class ByteReader {
   public:
    ByteReader(const uint8_t* bytes, size_t size) : at_(bytes), left_(size) {}

    uint64_t fixed(int bytes) {
        const uint8_t* from = take(bytes);
        uint64_t value = 0;
        for (int i = 0; from && i < bytes; ++i) value |= uint64_t{from[i]} << (8 * i);
        return value;
    }
    int64_t fixed_signed(int bytes) {
        const int unused = 64 - 8 * bytes;
        return static_cast<int64_t>(fixed(bytes) << unused) >> unused;
    }
    int64_t varint(int64_t highest) {
        const uint64_t value = raw_varint();
        if (value > static_cast<uint64_t>(highest)) failed_ = true;
        return failed_ ? 0 : static_cast<int64_t>(value);
    }
    /// `base` plus a signed_varint(), which must be from `lowest` to `highest`.
    int64_t difference(int64_t base, int64_t lowest, int64_t highest) {
        const uint64_t raw = raw_varint();
        const auto change = static_cast<int64_t>(raw >> 1 ^ (0 - (raw & 1)));
        int64_t value = 0;
        if (__builtin_add_overflow(base, change, &value) || value < lowest || value > highest) failed_ = true;
        return failed_ ? lowest : value;
    }
    /// The next bytes in place; null if there are not that many.
    const uint8_t* take(size_t size) {
        if (size > left_) failed_ = true;
        if (failed_) return nullptr;
        const uint8_t* bytes = at_;
        at_ += size;
        left_ -= size;
        return bytes;
    }
    bool failed() const { return failed_; }
    /// Everything was read, without a failure.
    bool done() const { return !failed_ && left_ == 0; }

   private:
    uint64_t raw_varint() {
        uint64_t value = 0;
        for (int shift = 0; shift < 64; shift += 7) {
            const uint8_t* byte = take(1);
            if (!byte) return 0;
            value |= static_cast<uint64_t>(*byte & 127) << shift;
            if (*byte < 128) return value;
        }
        failed_ = true;
        return 0;
    }

    const uint8_t* at_;
    size_t left_;
    bool failed_ = false;
};

}
