#pragma once

#include <string>

#include "solar/roof.hpp"

/// Counts what would be written to the flash.
class FakeRoof final : public solar::RoofStore {
   public:
    std::string_view load() override { return text; }
    bool save(std::string_view new_text) override {
        if (broken) return false;
        writes += new_text != text;
        text = new_text;
        return true;
    }

    std::string text;
    int writes = 0;
    bool broken = false;
};
