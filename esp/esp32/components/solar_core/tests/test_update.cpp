#include "fake_release.hpp"
#include "text_sink.hpp"

using solar::Outcome;
using solar::Proof;

namespace {

constexpr size_t kProgramAt = 0x10000;
constexpr char kOffline[] = "Could not reach GitHub. Check the internet connection, then try again.";
constexpr char kFailed[] = "The update did not work, so nothing changed.";
constexpr char kTestFailed[] = "The new version failed its test, so nothing changed.";

/// The file of release 1.3.0, as it is flashed over USB.
std::string release_file() {
    std::string file(kProgramAt, '\xFF');
    file.replace(0x8000, 0xC00, std::string(0xC00, 't'));
    file += std::string(0x30, 'p') + "1.3.0" + std::string(200, '\0');
    return file;
}

struct Board {
    FakeClock clock;
    FakeLock lock;
    FakeInternet internet{clock, lock};
    FakeSlots slots;
    solar::Updater updater{internet, slots, clock, lock, kFirmware};
    const std::string file = release_file();

    Board() {
        internet.release(file);
        slots.program = file.substr(kProgramAt);
    }

    std::string status() const {
        return json_text([this](solar::Json& json) { updater.write_status(json); });
    }
    /// The status after `"version": "1.2.3", `.
    void expect(const std::string& rest) const {
        const std::string now = status();
        if (now == R"({"version": "1.2.3", )" + rest + "}") return;
        std::fprintf(stderr, "%s\n", now.c_str());
        EXPECT(false);
    }
    void expect_no_news(const char* problem) const {
        expect(R"("latest": null, "available": false, "step": null, "problem": ")" + std::string(problem) +
               R"(", "by_hand": false, "notes": null, "last": null)");
    }
    void expect_found(const std::string& step, const std::string& problem, bool by_hand = false) const {
        const auto quoted = [](const std::string& text) { return text.empty() ? "null" : '"' + text + '"'; };
        expect(R"("latest": "1.3.0", "available": true, "step": )" + quoted(step) + R"(, "problem": )" +
               quoted(problem) + R"(, "by_hand": )" + (by_hand ? "true" : "false") + R"(, "notes": ")" + kTagUrl +
               R"(", "last": null)");
    }
    /// Says yes to the release, which must not get installed.
    void expect_problem(const std::string& problem, bool by_hand = false) {
        updater.check();
        EXPECT(updater.accept("1.3.0"));
        updater.run();
        expect_found("", problem, by_hand);
        EXPECT(slots.written.empty() && slots.restarts == 0);
    }
};

void test_update() {
    Board board;
    board.expect(R"("latest": null, "available": false, "step": null, "problem": null, "by_hand": false, )"
                 R"("notes": null, "last": null)");
    EXPECT(!board.updater.accept("") && !board.updater.accept("1.3.0"));
    board.updater.run();
    EXPECT(board.internet.asked.empty());

    board.updater.check();
    board.expect_found("", "");
    EXPECT(!board.updater.accept("1.3.1") && !board.updater.is_running());

    EXPECT(board.updater.accept("1.3.0") && board.updater.is_running());
    board.expect_found("download", "");
    EXPECT(board.updater.accept("1.3.0"));
    const size_t asked = board.internet.asked.size();
    board.updater.check();
    EXPECT(board.internet.asked.size() == asked);

    std::vector<std::string> steps = {"test", "restart"};
    board.slots.on_step = [&] {
        EXPECT(!steps.empty());
        board.expect_found(steps.front(), "");
        steps.erase(steps.begin());
    };
    board.updater.run();
    EXPECT(steps.empty() && board.slots.restarts == 1);
    EXPECT(board.slots.written == board.slots.program);
}

void test_looking_for_a_release() {
    Board board;
    board.internet.pages.clear();
    board.updater.check();
    board.expect_no_news(kOffline);

    for (const Page& page :
         {Page{404, "", "no"}, Page{302, "https://github.com/someone/solar/releases"},
          Page{302, "http://github.com/someone/solar/releases/tag/v1.3.0"}, Page{302, "https://" + std::string(3000, 'x')},
          Page{302, kTagUrl + std::string("-beta")}, Page{302, "https://github.com/someone/solar/releases/tag/v1.3"}}) {
        board.internet.release(board.file);
        board.internet.pages[page.location] = {};
        board.internet.pages[kLatestUrl] = page;
        board.updater.check();
        board.expect_no_news(kOffline);
    }
    board.internet.release(board.file);
    board.internet.pages[kTagUrl].status = 404;
    board.updater.check();
    board.expect_no_news(kOffline);

    board.internet.release(board.file);
    board.updater.check();
    board.expect_found("", "");
    board.internet.pages.clear();
    board.updater.check();
    board.expect_found("", kOffline);
}

/// Of a version that is not newer, the page says "You have the newest version".
void test_no_newer_release() {
    for (const char* latest : {"1.2.3", "1.2.2", "0.13.9"}) {
        Board board;
        const std::string tag = std::string("https://github.com/someone/solar/releases/tag/v") + latest;
        board.internet.pages[kLatestUrl].location = tag;
        board.internet.pages[tag] = {};
        board.updater.check();
        board.expect(R"("latest": ")" + std::string(latest) + R"(", "available": false, "step": null, "problem": null, )" +
                     R"("by_hand": false, "notes": ")" + tag + R"(", "last": null)");
        EXPECT(!board.updater.accept(latest));
    }
}

/// A repository with a new name answers with one more redirect.
void test_redirects() {
    for (int count = 1; count <= 8; ++count) {
        Board board;
        std::string from = kLatestUrl;
        for (int i = 1; i < count; ++i) {
            const std::string to = "https://github.com/" + std::to_string(i);
            board.internet.pages[from] = {301, to};
            from = to;
        }
        board.internet.pages[from] = {302, kTagUrl};
        board.updater.check();
        count <= solar::Updater::kMaxRedirects ? board.expect_found("", "") : board.expect_no_news(kOffline);
        EXPECT(board.internet.asked.size() == static_cast<size_t>(std::min(count, solar::Updater::kMaxRedirects) + 1));
        for (size_t i = 0; i < board.internet.time_left.size(); ++i) {
            EXPECT(board.internet.time_left[i] == solar::Updater::kCheckMs - i * 1000);
        }
    }
}

void test_any_pieces() {
    for (const size_t piece : {1, 7, 1000, 1024, 4096, 65536, 65537}) {
        Board board;
        board.internet.piece = piece;
        board.updater.check();
        EXPECT(board.updater.accept("1.3.0"));
        board.updater.run();
        EXPECT(board.slots.restarts == 1 && board.slots.written == board.slots.program);
    }
}

/// The connection ends too soon at any place, or the server's file does.
void test_short_files() {
    Board board;
    Page& page = board.internet.pages["https://files.example/1"];
    for (size_t length = 0; length < board.file.size(); ++length) {
        page.body = std::string_view(board.file).substr(0, length);
        page.outcome = Outcome::kUnreachable;
        board.expect_problem(kFailed);
        page.outcome = Outcome::kOk;
        board.expect_problem(length < kProgramAt + 0x30 + sizeof "1.3.0" ? kFailed : kTestFailed);
    }
}

void test_wrong_files() {
    Board board;
    board.slots.begins = false;
    board.expect_problem(kFailed);
    board.slots.begins = true;

    Page& page = board.internet.pages["https://files.example/1"];
    std::string changed = board.file;
    page.body = changed;
    for (const size_t place : {0x8000, 0x8BFF}) {
        changed[place] ^= 1;
        board.expect_problem("This version needs the USB cable.", true);
        page.status = 404;
        board.expect_problem(kFailed);
        page.status = 200;
        changed[place] ^= 1;
    }
    for (const size_t place : {0x10030, 0x10035}) {
        changed[place] ^= 1;
        board.expect_problem(kFailed);
        changed[place] ^= 1;
    }
    changed.back() ^= 1;
    board.expect_problem(kTestFailed);

    page.outcome = Outcome::kTlsFailed;
    board.expect_problem(kFailed);
    board.internet.pages.erase(kFileUrl);
    board.expect_problem(kFailed);
}

void test_last_update() {
    const struct {
        const char* other;
        bool failed;
        const char* last;
    } cases[] = {
        {"", false, "null"},
        {"", true, "null"},
        {"1.2.2", false, R"({"from": "1.2.2", "to": "1.2.3", "ok": true})"},
        {"1.3.0", true, R"({"from": "1.2.3", "to": "1.3.0", "ok": false})"},
        {"1.3.0", false, "null"},
        {"1.2.3", false, "null"},
        {"\xFF\xFF", true, "null"},
    };
    for (const auto& test : cases) {
        Board board;
        board.slots.other = test.other;
        board.slots.failed = test.failed;
        board.expect(R"("latest": null, "available": false, "step": null, "problem": null, "by_hand": false, )"
                     R"("notes": null, "last": )" + std::string(test.last));
    }
}

/// The page goes on saying "Restart" until the new version stays.
void test_a_version_on_trial() {
    Board board;
    board.slots.other = "1.2.2";
    board.slots.trial = true;
    board.expect(R"("latest": "1.2.3", "available": false, "step": "restart", "problem": null, "by_hand": false, )"
                 R"("notes": "https://github.com/someone/solar/releases/tag/v1.2.3", "last": null)");
}

void test_proof() {
    EXPECT(solar::judge(0, true) == Proof::kWait && solar::judge(119'999, true) == Proof::kWait);
    EXPECT(solar::judge(120'000, true) == Proof::kPassed && solar::judge(500'000, true) == Proof::kPassed);
    EXPECT(solar::judge(120'000, false) == Proof::kWait && solar::judge(239'999, false) == Proof::kWait);
    EXPECT(solar::judge(240'000, false) == Proof::kFailed);
}

}

int main() {
    test_update();
    test_looking_for_a_release();
    test_no_newer_release();
    test_redirects();
    test_any_pieces();
    test_short_files();
    test_wrong_files();
    test_last_update();
    test_a_version_on_trial();
    test_proof();
}
