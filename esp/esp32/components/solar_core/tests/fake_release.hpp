#pragma once

#include <functional>

#include "fake_pvs.hpp"
#include "solar/update.hpp"

inline constexpr solar::Firmware kFirmware{"1.2.3", "esp32c3", "https://github.com/someone/solar"};
inline constexpr char kLatestUrl[] = "https://github.com/someone/solar/releases/latest";
inline constexpr char kTagUrl[] = "https://github.com/someone/solar/releases/tag/v1.3.0";
inline constexpr char kFileUrl[] = "https://github.com/someone/solar/releases/download/v1.3.0/solar-monitor-esp32c3.bin";

struct Page {
    int status = 200;
    /// Where it redirects to, or "".
    std::string location = "";
    std::string_view body = "";
    solar::Outcome outcome = solar::Outcome::kOk;
};

/// Pages at made-up addresses; no others answer. Every request takes a second.
class FakeInternet final : public solar::Internet {
   public:
    FakeInternet(FakeClock& clock, const FakeLock& lock) : clock_(clock), lock_(lock) {}

    solar::WebReply ask(const solar::WebRequest& request, solar::WebSink& sink) override {
        EXPECT(lock_.taken == 0);
        EXPECT(!request.body && request.headers.empty());
        asked.emplace_back(request.url);
        time_left.push_back(request.total_ms);
        clock_.pass(1);
        const auto found = pages.find(asked.back());
        if (found == pages.end()) return {};
        const Page& page = found->second;
        sink.on_header("Content-Type", "text/html");
        if (!page.location.empty()) sink.on_header("location", page.location);
        for (std::string_view left = page.body; !left.empty(); left.remove_prefix(std::min(piece, left.size()))) {
            if (!sink.on_body(left.substr(0, piece))) return {solar::Outcome::kStopped, page.status};
        }
        return {page.outcome, page.status};
    }

    /// Release 1.3.0 with this file.
    void release(std::string_view file) {
        pages[kLatestUrl] = {302, kTagUrl, "moved"};
        pages[kTagUrl] = {200, "", "<html>"};
        pages[kFileUrl] = {302, "https://files.example/1", "moved"};
        pages["https://files.example/1"] = {200, "", file};
    }

    std::map<std::string, Page> pages;
    std::vector<std::string> asked;
    std::vector<uint32_t> time_left;
    size_t piece = std::string::npos;

   private:
    FakeClock& clock_;
    const FakeLock& lock_;
};

class FakeSlots final : public solar::Slots {
   public:
    bool begin() override {
        written.clear();
        return begins;
    }
    std::string_view table() const override { return used_table; }
    bool write(std::string_view bytes) override {
        written += bytes;
        return true;
    }
    bool finish() override {
        on_step();
        return written == program;
    }
    void abort() override { written.clear(); }
    void restart() override {
        on_step();
        ++restarts;
    }
    std::string_view other_version() const override { return other; }
    bool other_failed() const override { return failed; }
    bool on_trial() const override { return trial; }

    bool begins = true;
    std::string used_table = std::string(0xC00, 't');
    /// The only one that passes the check.
    std::string program;
    std::string other;
    bool failed = false;
    bool trial = false;
    std::function<void()> on_step = [] {};

    std::string written;
    int restarts = 0;
};
