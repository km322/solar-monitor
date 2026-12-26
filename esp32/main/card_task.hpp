#pragma once

#include "solar/card_copy.hpp"

/// Keeps the SD card up to date, apart from the PVS task so that a slow or broken card never holds up a poll.
namespace card_task {

/// `copy` must outlive the task.
void start(solar::CardCopy& copy);

}
