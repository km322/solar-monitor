#pragma once

#include "solar/card_copy.hpp"

/// The task that keeps the SD card up to date. It is apart from the PVS task, so that a slow or broken card never holds
/// up a poll.
namespace card_task {

/// `copy` must stay.
void start(solar::CardCopy& copy);

}
