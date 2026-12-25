#include "scanner.hpp"

#include <fcntl.h>
#include <sys/socket.h>
#include <unistd.h>

#include <algorithm>
#include <cerrno>
#include <cstdio>

#include "esp_log.h"
#include "esp_netif.h"
#include "esp_task_wdt.h"
#include "esp_timer.h"
#include "net_common.hpp"

namespace {

constexpr char kTag[] = "scanner";
constexpr uint16_t kHttpsPort = 443;
constexpr uint32_t kMaxAddresses = 1024;
constexpr int64_t kConnectUs = 500'000;

int start_connecting(uint32_t address) {
    const int socket = ::socket(AF_INET, SOCK_STREAM, 0);
    if (socket < 0) return -1;
    sockaddr_in target = {};
    target.sin_family = AF_INET;
    target.sin_port = htons(kHttpsPort);
    target.sin_addr.s_addr = htonl(address);
    fcntl(socket, F_SETFL, O_NONBLOCK);
    if (connect(socket, reinterpret_cast<sockaddr*>(&target), sizeof target) == 0 || errno == EINPROGRESS)
        return socket;
    close(socket);
    return -1;
}

}

bool HomeScanner::next(bool restart, solar::Host& host) {
    if (restart && !begin()) return false;
    while (open_count_ == 0 && next_ < end_) {
        esp_task_wdt_reset();
        try_some();
    }
    if (open_count_ == 0) return false;
    const uint32_t address = open_[--open_count_];
    char text[16];
    std::snprintf(text, sizeof text, "%u.%u.%u.%u", static_cast<unsigned>(address >> 24),
                  static_cast<unsigned>(address >> 16 & 255), static_cast<unsigned>(address >> 8 & 255),
                  static_cast<unsigned>(address & 255));
    host.assign(text);
    return true;
}

bool HomeScanner::begin() {
    next_ = end_ = 0;
    open_count_ = 0;
    esp_netif_ip_info_t info;
    esp_netif_t* const netif = esp_netif_get_default_netif();
    if (!netif || esp_netif_get_ip_info(netif, &info) != ESP_OK || info.ip.addr == 0) return false;
    own_ = ntohl(info.ip.addr);
    const uint32_t size = std::min(~ntohl(info.netmask.addr), kMaxAddresses - 1) + 1;
    const uint32_t network = own_ & ~(size - 1);
    next_ = network + 1;
    end_ = network + size - 1;
    ESP_LOGI(kTag, "looking for the PVS at %lu addresses", static_cast<unsigned long>(size));
    return true;
}

void HomeScanner::try_some() {
    struct Attempt {
        uint32_t address;
        int socket;
    } attempts[kAtOnce];
    int count = 0;
    for (; count < kAtOnce && next_ < end_; ++next_) {
        if (next_ == own_) continue;
        const int socket = start_connecting(next_);
        if (socket >= 0) attempts[count++] = {next_, socket};
    }
    const int64_t deadline = esp_timer_get_time() + kConnectUs;
    while (count > 0) {
        const int64_t left = std::max<int64_t>(deadline - esp_timer_get_time(), 0);
        timeval timeout = {.tv_sec = 0, .tv_usec = static_cast<suseconds_t>(left)};
        fd_set ready;
        FD_ZERO(&ready);
        int highest = 0;
        for (int i = 0; i < count; ++i) {
            FD_SET(attempts[i].socket, &ready);
            highest = std::max(highest, attempts[i].socket);
        }
        if (select(highest + 1, nullptr, &ready, nullptr, &timeout) <= 0) break;
        Attempt* const waiting =
            std::partition(attempts, attempts + count, [&](const Attempt& a) { return !FD_ISSET(a.socket, &ready); });
        for (Attempt* done = waiting; done != attempts + count; ++done) {
            if (net::is_connected(done->socket)) open_[open_count_++] = done->address;
            close(done->socket);
        }
        count = static_cast<int>(waiting - attempts);
    }
    for (int i = 0; i < count; ++i) close(attempts[i].socket);
}
