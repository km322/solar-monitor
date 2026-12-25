#include "solar/dns.hpp"

namespace solar {
namespace {

constexpr size_t kHeaderBytes = 12;
constexpr uint8_t kResponse = 0x80;
constexpr uint8_t kOpcode = 0x78;
constexpr uint8_t kRecursionDesired = 0x01;
constexpr uint8_t kAuthoritative = 0x04;
constexpr uint8_t kNamePointer = 0xC0;
constexpr uint8_t kSecondsToKeep = 60;

}

size_t answer_dns(uint8_t* packet, size_t length, size_t room, uint32_t address) {
    if (length < kHeaderBytes || packet[2] & (kResponse | kOpcode) || packet[4] != 0 || packet[5] != 1) return 0;
    size_t end = kHeaderBytes;
    while (end < length && packet[end] != 0) {
        if (packet[end] & kNamePointer) return 0;
        end += packet[end] + 1;
    }
    end += 5;
    if (end > length) return 0;
    const bool wants_ipv4 = packet[end - 4] == 0 && packet[end - 3] == 1;
    packet[2] = static_cast<uint8_t>(kResponse | kAuthoritative | (packet[2] & kRecursionDesired));
    packet[3] = 0;
    std::memset(packet + 6, 0, kHeaderBytes - 6);
    if (!wants_ipv4) return end;
    const uint8_t record[] = {kNamePointer, kHeaderBytes, 0, 1, 0, 1, 0, 0, 0, kSecondsToKeep, 0, 4,
                              static_cast<uint8_t>(address >> 24), static_cast<uint8_t>(address >> 16),
                              static_cast<uint8_t>(address >> 8), static_cast<uint8_t>(address)};
    if (end + sizeof record > room) return 0;
    packet[7] = 1;
    std::memcpy(packet + end, record, sizeof record);
    return end + sizeof record;
}

}
