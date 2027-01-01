#pragma once

#include "solar/pge_sync.hpp"
#include "solar/roof.hpp"
#include "solar/setup.hpp"
#include "solar/sign_in.hpp"

namespace settings {

/// What is saved; fields that never were are empty.
solar::Settings load();

/// The key of the dashboard's cookies. Every save makes a new one, which signs everybody out.
void load_secret(solar::Digest& secret);

/// Another pge.com login also forgets what the check against PG&E stored.
bool save(const solar::Settings& settings);

/// The roof drawing, stored beside the settings. Saving those, or an update, leaves it as it is.
class RoofFlash final : public solar::RoofStore {
   public:
    /// `buffer` has kMaxRoofBytes, for load().
    explicit RoofFlash(char* buffer) : buffer_(buffer) {}

    std::string_view load() override;
    bool save(std::string_view text) override;

   private:
    char* const buffer_;
};

/// What the check against PG&E stores, beside the settings too.
class PgeFlash final : public solar::PgeStore {
   public:
    bool load(Part part, void* data, size_t size) override;
    bool save(Part part, const void* data, size_t size) override;
};

}
