#include "solar/dns.hpp"

#include <random>
#include <string>
#include <vector>

#include "expect.hpp"

using namespace solar;

namespace {

constexpr uint32_t kAddress = 0xC0A80401;

std::string question(char type) {
    using namespace std::string_literals;
    return "\x12\x34\x01\x20\0\1\0\0\0\0\0\1"s + "\7captive\5apple\3com\0\0"s + type + "\0\1"s;
}

std::string answer(std::string packet, size_t room = 512) {
    const size_t length = packet.size();
    packet.resize(512);
    auto* bytes = reinterpret_cast<uint8_t*>(packet.data());
    packet.resize(answer_dns(bytes, length, room, kAddress));
    return packet;
}

void test_every_name_is_the_board() {
    using namespace std::string_literals;
    const std::string asked = question(1);
    EXPECT(answer(asked) == "\x12\x34\x85\0\0\1\0\1\0\0\0\0"s + asked.substr(12) +
                                "\xC0\x0C\0\1\0\1\0\0\0\x3C\0\4\xC0\xA8\4\1"s);
}

void test_ipv6_has_no_answer() {
    using namespace std::string_literals;
    const std::string asked = question(28);
    EXPECT(answer(asked) == "\x12\x34\x85\0\0\1\0\0\0\0\0\0"s + asked.substr(12));
}

void test_the_rest_is_ignored() {
    std::string is_answer = question(1);
    is_answer[2] = static_cast<char>(0x81);
    EXPECT(answer(is_answer).empty());
    for (size_t length = 0; length < question(1).size(); ++length) EXPECT(answer(question(1).substr(0, length)).empty());
    EXPECT(answer(question(1), question(1).size() + 15).empty());
}

void test_random_bytes() {
    std::mt19937 random(1);
    for (int i = 0; i < 200'000; ++i) {
        const size_t length = random() % 64;
        std::vector<uint8_t> packet(length + 16);
        for (size_t k = 0; k < length; ++k) packet[k] = static_cast<uint8_t>(random() % (k < 12 ? 2 : 256));
        EXPECT(answer_dns(packet.data(), length, packet.size(), kAddress) <= packet.size());
    }
}

}

int main() {
    test_every_name_is_the_board();
    test_ipv6_has_no_answer();
    test_the_rest_is_ignored();
    test_random_bytes();
}
