#pragma once

#include "solar/card.hpp"
#include "solar/history.hpp"
#include "solar/json.hpp"
#include "solar/logger.hpp"
#include "solar/timezone.hpp"

namespace solar {

struct CheckTools {
    PvsClient& client;
    Transport& transport;
    Scanner& scanner;
    const Clock& clock;
    const Logger& logger;
    const HistoryReader& history;
    Lock& lock;
    const TimeZone& zone;
    /// Overwritten.
    Readings& readings;
    /// The address from the setup page, or empty.
    Host configured;
    Serial serial;
    /// Null without an SD card reader.
    const CardStatus* card = nullptr;
};

/// Runs the connection test, on the PVS task, and writes the answer of POST /api/check meanwhile: the Python app's
/// members and texts, but "steps" first, as the counts are only known at the end, no MAC address, a step for the SD
/// card, and advice that fits a board.
void run_check(const CheckTools& tools, Json& json);

}
