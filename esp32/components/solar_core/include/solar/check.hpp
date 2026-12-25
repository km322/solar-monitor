#pragma once

#include "solar/card.hpp"
#include "solar/history.hpp"
#include "solar/json.hpp"
#include "solar/logger.hpp"
#include "solar/timezone.hpp"

namespace solar {

/// `lock` is taken only while reading the history, `readings` are overwritten, and `configured` is the
/// address from the setup page, or empty.
struct CheckTools {
    PvsClient& client;
    Transport& transport;
    Scanner& scanner;
    const Clock& clock;
    const Logger& logger;
    const HistoryReader& history;
    Lock& lock;
    const TimeZone& zone;
    Readings& readings;
    Host configured;
    Serial serial;
    /// Null without an SD card reader.
    const CardStatus* card = nullptr;
};

/// Runs the connection test on the PVS task and writes the answer of POST /api/check while it runs.
/// The object has the same members as the Python app's, with "steps" first because the counts are only
/// known at the end. The texts are check.py's word for word, except: no MAC address line, a step
/// for the SD card, and advice that fits the board instead of a computer.
void run_check(const CheckTools& tools, Json& json);

}
