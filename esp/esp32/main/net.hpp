#pragma once

#include <cstdint>

#include "solar/types.hpp"

/// Wi-Fi on a board, the emulator's Ethernet in a QEMU build.
namespace net {

inline constexpr char kHostName[] = "solar-monitor";
inline constexpr char kHomeUrl[] = "http://solar-monitor.local";

/// Joins the home network and keeps rejoining it for as long as the board runs. Returns at once.
void start_station(const char* wifi_name, const char* password);

/// The Wi-Fi names in range, strongest first, each once. In QEMU there are none.
int find_networks(solar::Text<33>* names, int max);

/// Opens the board's own network for the setup page, after find_networks(). In QEMU this is the same Ethernet.
void start_setup_network(const char* wifi_name, const char* password);

/// Waits up to `ms` for an address on the home network; false if there is none by then.
bool wait_until_online(uint32_t ms);

/// That address, "192.168.1.50"; empty without one.
solar::Text<16> address();

}
