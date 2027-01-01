#pragma once

#include <cstddef>
#include <cstdint>

namespace solar {

inline constexpr size_t kSectorBytes = 4096;

/// Whole flash sectors, readable in place. Writing only turns 1 bits into 0; erasing sets a sector back to all 1s.
/// DESIGN.md section 2 says what a power cut may leave.
class Flash {
   public:
    virtual const uint8_t* data() const = 0;  ///< always shows what was written last
    virtual size_t size() const = 0;
    /// What data() shows, from its start: size(), or more where the partition was larger before.
    virtual size_t readable() const = 0;
    virtual bool write(size_t offset, const void* bytes, size_t length) = 0;
    virtual bool erase_sector(size_t offset) = 0;

   protected:
    ~Flash() = default;
};

/// The zlib one. `start` is the crc of the bytes before these.
uint32_t crc32(const void* bytes, size_t length, uint32_t start = 0);

}
