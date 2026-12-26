#pragma once

#include <algorithm>
#include <functional>
#include <map>
#include <string>

#include "expect.hpp"
#include "solar/card.hpp"

/// A card in memory. It can be out of the board, be full, or lose its power at any change.
class FakeCard final : public solar::Card {
   public:
    using Files = std::map<std::string, std::string>;

    Mount mount() override {
        mounted_ = result == Mount::kReady && !out;
        return out ? Mount::kNoCard : result;
    }
    void unmount() override {
        mounted_ = false;
        open_.clear();
    }
    bool answers() override { return usable(); }
    uint64_t free_bytes() override { return free; }

    std::optional<size_t> size(const char* name) override {
        const auto file = files.find(name);
        return usable() && file != files.end() ? std::optional(file->second.size()) : std::nullopt;
    }
    bool read(const char* name, size_t from, solar::Sink& to) override {
        const auto file = files.find(name);
        if (!usable() || file == files.end()) return false;
        for (size_t at = from; at < file->second.size(); at += 512) {
            if (!to.write(std::string_view(file->second).substr(at, 512))) return false;
        }
        return true;
    }
    solar::Text<16> first_name(const char* folder) override {
        const std::string start = std::string(folder) + "/";
        for (const auto& [name, text] : files) {
            if (name.compare(0, start.size(), start) != 0 || !std::isdigit(name[start.size()])) continue;
            const std::string rest = name.substr(start.size());
            return solar::Text<16>(std::string_view(rest).substr(0, rest.find('/')));
        }
        return {};
    }
    bool truncate(const char* name, size_t size) override {
        if (!change()) return false;
        files.at(name).resize(size);
        return true;
    }
    bool rename(const char* from, const char* to) override {
        if (!change()) return false;
        files[to] = files.at(from);
        files.erase(from);
        return true;
    }

    bool open(const char* name, bool append) override {
        EXPECT(open_.empty());
        if (!change()) return false;
        if (on_open) on_open(name);
        open_ = name;
        if (!append) files[name].clear();
        files[name];
        return true;
    }
    /// A power cut leaves some of the bytes of the write it hits.
    bool write(std::string_view piece) override {
        EXPECT(!open_.empty());
        if (change()) {
            files[open_] += piece;
            return true;
        }
        if (cut_now_) files[open_] += piece.substr(0, static_cast<size_t>(changes) * 97 % (piece.size() + 1));
        cut_now_ = false;
        return false;
    }
    bool close() override {
        open_.clear();
        return change();
    }

    Files files;
    Mount result = Mount::kReady;
    bool out = false;
    uint64_t free = 30'000'000'000;
    int changes = 0;
    std::function<void(const std::string& name)> on_open;
    int cut_at = 0;  ///< the number of the change that the power cut hits; 0: none

   private:
    bool usable() const { return mounted_ && !out; }
    bool change() {
        if (!usable()) return false;
        cut_now_ = ++changes == cut_at;
        if (cut_now_) out = true;
        return !cut_now_;
    }

    bool mounted_ = false;
    bool cut_now_ = false;
    std::string open_;
};
