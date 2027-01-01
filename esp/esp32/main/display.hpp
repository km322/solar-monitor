#pragma once

#include "solar/screen.hpp"
#include "solar/setup.hpp"
#include "solar/web.hpp"

/// The small display, on boards that have one.
namespace display {

/// False for pins that this chip doesn't have, or that its flash or the BOOT button uses.
bool usable(const solar::DisplayPins& pins);

/// What the picture is made from. All of it must outlive the task.
struct Sources {
    const solar::HistoryReader& history;
    const solar::Logger& logger;
    const solar::Clock& clock;
    const solar::TimeZone& zone;
    solar::Lock& lock;
};

/// Does nothing without a display.
void start(const solar::ChosenDisplay& chosen, const Sources& sources);

}
