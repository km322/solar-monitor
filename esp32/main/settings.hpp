#pragma once

#include "solar/setup.hpp"
#include "solar/sign_in.hpp"

namespace settings {

/// What is saved; fields that never were are empty.
solar::Settings load();

/// The key of the dashboard's cookies. Every save makes a new one, which signs everybody out.
void load_secret(solar::Digest& secret);

bool save(const solar::Settings& settings);

}
