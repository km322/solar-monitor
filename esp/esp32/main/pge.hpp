#pragma once

#include "solar/pge_sync.hpp"
#include "solar/setup.hpp"

/// The check against PG&E, which runs on the PVS task.
namespace pge {

/// Null without a pge.com login. On the heap, so that only boards with one give up the memory. `settings` must outlive
/// it.
solar::PgeSync* make_sync(const solar::Settings& settings, const solar::HistoryReader& history,
                          const solar::TimeZone& zone, const solar::Clock& clock, solar::Lock& lock);

}
