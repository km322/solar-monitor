#include <cstdlib>
#include <iostream>
#include <memory>
#include <string>
#include <vector>

#include "fake_pge.hpp"
#include "fake_roof.hpp"
#include "relay_internet.hpp"
#include "sim_flash.hpp"
#include "solar/check.hpp"
#include "solar/history_store.hpp"
#include "solar/web.hpp"

namespace {

constexpr char kSerial[] = "ZT000000000000T0001";
constexpr char kIdentity[] = R"({"/sys/info/serialnum": "ZT000000000000T0001", "/sys/info/model": "PVS6",)"
                             R"( "/sys/info/sw_rev": "2025.09.04.61845"})";

#include "dashboard_files.inc"

using Words = std::vector<std::string>;

class HostClock final : public solar::Clock {
   public:
    solar::Time now() const override { return time; }
    bool is_set() const override { return time > 0; }
    uint64_t uptime_ms() const override { return static_cast<uint64_t>(time) * 1000; }
    std::optional<uint64_t> internet_age_ms() const override { return 0; }
    solar::Time built() const override { return 0; }
    void set(solar::Time) override {}
    solar::Time time = 0;
};

class NoLock final : public solar::Lock {
   public:
    void take() override {}
    void give() override {}
};

/// A PVS that sends the replies of the newest command.
class Pvs final : public solar::Transport, public solar::Scanner {
   public:
    solar::Reply get(const solar::Host&, const char* path, const char*, uint32_t, solar::BodySink& body) override {
        solar::Reply reply;
        if (!online) return reply;
        const std::string_view asked(path);
        const std::string& text = asked == solar::kIdentityPath ? identity
                                  : asked == solar::kLoginPath  ? session
                                  : asked == solar::kLivePath   ? live
                                  : asked == solar::kMetersPath ? meters
                                                                : panels;
        reply.status = text.empty() ? 400 : 200;
        reply.outcome = body.on_body(text.empty() ? "{}" : text) ? solar::Reply::Outcome::kOk
                                                                 : solar::Reply::Outcome::kStopped;
        return reply;
    }
    bool next(bool, solar::Host&) override { return false; }

    bool online = true;
    std::string live, meters, panels;

   private:
    const std::string identity = kIdentity;
    const std::string session = R"({"session": "s1"})";
};

/// GitHub, whose newest release is always newer.
class GitHub final : public solar::Internet {
   public:
    solar::WebReply ask(const solar::WebRequest& request, solar::WebSink& sink) override {
        const std::string url(request.url);
        const size_t latest = url.find("latest");
        if (latest == std::string::npos) return {solar::Outcome::kOk, 200};
        sink.on_header("Location", url.substr(0, latest) + "tag/v99.0.0");
        return {solar::Outcome::kOk, 302};
    }
};

class NoSlots final : public solar::Slots {
   public:
    bool begin() override { return false; }
    std::string_view table() const override { return ""; }
    bool write(std::string_view) override { return false; }
    bool finish() override { return false; }
    void abort() override {}
    void restart() override {}
    std::string_view other_version() const override { return ""; }
    bool other_failed() const override { return false; }
    bool on_trial() const override { return false; }
};

/// Has every file of the dashboard, but answers without their contents.
class HostResponse final : public solar::Response {
   public:
    explicit HostResponse(bool is_head) : is_head_(is_head) {}

    void start(int status, const char* type, const char* cache_control, std::string_view headers) override {
        head = "Status: " + std::to_string(status) + "\r\nContent-Type: " + type + "\r\nCache-Control: " + cache_control +
               "\r\n" + std::string(headers);
    }
    bool write(std::string_view piece) override {
        if (!is_head_) body += piece;
        return !is_head_;
    }
    bool send_file(std::string_view name) override {
        for (const StaticFile& file : kStaticFiles) {
            if (name != file.name) continue;
            start(200, file.type, "no-cache", "");
            return true;
        }
        return false;
    }
    void allow_more_time() override {}

    std::string head, body;

   private:
    const bool is_head_;
};

/// All of solar_core between two power cuts.
struct Board {
    Board(SimFlash& flash, FakeRoof& roof, FakePgeStore& pge_store, Pvs& pvs, HostClock& the_clock,
          const Words& settings)
        : zone(*solar::TimeZone::find(settings[1])),
          store(flash, zone),
          client(pvs, the_clock),
          logger(client, pvs, pvs, store, the_clock, readings, lock),
          live(lock),
          pge_words(settings),
          room(internet, the_clock, pge_login),
          pge(room, pge_store, store, zone, the_clock, lock),
          updater(github, slots, the_clock, lock, {kAppVersion, "esp32", "https://github.com/km322/solar-monitor"}),
          dashboard(store, logger, live, the_clock, lock, sessions, dashboard_settings, roof, updater),
          tools{client, pvs, pvs, the_clock, logger, store, lock, zone, readings, solar::Host(settings[2]), serial} {
        const bool has_pge = settings.size() > 5;
        if (has_pge) pge_login = {pge_words[5], pge_words[6], pge_words[7]};
        dashboard_settings = {solar::Text<64>("Test Home"),
                              &zone,
                              kAppVersion,
                              "http://solar-monitor.local",
                              nullptr,
                              has_pge ? &pge : nullptr};
        store.open();
        store.set_configured_host(tools.configured);
        logger.begin(tools.configured, serial);
        sessions.begin(settings[3], settings[4], secret);
    }

    const solar::TimeZone& zone;
    const solar::Serial serial{kSerial};
    const solar::Digest secret = {1, 2, 3};
    NoLock lock;
    solar::HistoryStore store;
    solar::Readings readings;
    solar::PvsClient client;
    solar::Logger logger;
    solar::LiveFeed live;
    const Words pge_words;
    solar::PgeLogin pge_login;
    RelayInternet internet;
    FakePgeRoom room;
    solar::PgeSync pge;
    solar::Sessions sessions;
    solar::DashboardSettings dashboard_settings;
    GitHub github;
    NoSlots slots;
    solar::Updater updater;
    solar::Dashboard dashboard;
    solar::CheckTools tools;
};

/// `ask <time> <method> <target> [<name>=<value>]...`
void ask(Board& board, const Words& words) {
    solar::Request request;
    const std::string& method = words[2];
    request.method = method == "GET"    ? solar::Method::kGet
                     : method == "HEAD" ? solar::Method::kHead
                     : method == "POST" ? solar::Method::kPost
                                        : solar::Method::kOther;
    request.target = words[3];
    request.client = "192.168.1.20";
    for (size_t i = 4; i < words.size(); ++i) {
        const std::string_view word(words[i]);
        const std::string_view name = word.substr(0, word.find('='));
        const std::string_view value = word.substr(name.size() + 1);
        if (name == "Host") request.host = value;
        if (name == "Origin") request.origin = value;
        if (name == "Sec-Fetch-Site") request.fetch_site = value;
        if (name == "Cookie") request.cookies = value;
        if (name == "Content-Type") request.content_type = value;
        if (name == "body") request.body_too_large = value.size() > solar::kMaxBodyBytes;
        if (name == "body" && !request.body_too_large) request.body = value;
    }
    HostResponse response(request.method == solar::Method::kHead);
    const solar::Dashboard::Next next = board.dashboard.answer(request, response);
    if (next != solar::Dashboard::Next::kDone) {
        response.start(200, "application/json", "no-store", "");
        solar::Out out(response);
        solar::Json json(out);
        if (next == solar::Dashboard::Next::kFindUpdate) {
            board.updater.check();
            board.updater.write_status(json);
        } else {
            solar::run_check(board.tools, json);
        }
        out.finish();
    }
    std::cout << response.head.size() << ' ' << response.body.size() << '\n' << response.head << response.body;
}

Words split(const std::string& line) {
    Words words;
    size_t start = 0;
    for (size_t tab; (tab = line.find('\t', start)) != std::string::npos; start = tab + 1) {
        words.push_back(line.substr(start, tab - start));
    }
    words.push_back(line.substr(start));
    return words;
}

}

/// Runs the commands of tools/contract_test.py, one per line with a tab between words, over a flash of the
/// given number of sectors:
///
///     start <zone> <PVS address> <username> <password> [<pge.com username> <password> <account>]
///     poll <time> <live data> <meters> <panels>
///     fail <time>
///     live <time> <live data>
///     pge <time> <1 after a poll, else 0>
///     ask <time> <method> <target> [<name>=<value>]...
///     cut <operation> <damage>
///
/// Each is answered with one line: `start` with the number of writes to the flash so far, `ask` with the sizes of
/// the header and body that follow it. Before the line, `pge` can have requests for tools/relay.py.
int main(int, char** arguments) {
    SimFlash flash(std::strtoul(arguments[1], nullptr, 10));
    FakeRoof roof;
    FakePgeStore pge_store;
    HostClock clock;
    Pvs pvs;
    std::unique_ptr<Board> board;
    for (std::string line; std::getline(std::cin, line); std::cout.flush()) {
        const Words words = split(line);
        const std::string& command = words[0];
        if (command == "cut") {
            flash.cut_at(std::stoi(words[1]), std::stoi(words[2]));
            std::cout << "ok\n";
            continue;
        }
        if (command == "start") {
            flash.power_on();
            board = std::make_unique<Board>(flash, roof, pge_store, pvs, clock, words);
            std::cout << flash.operations() + roof.writes + pge_store.writes << '\n';
            continue;
        }
        clock.time = std::stoll(words[1]);
        if (command == "pge") {
            board->pge.work(words[2] == "1");
            std::cout << "ok\n";
            continue;
        }
        pvs.online = command != "fail";
        if (command == "ask") {
            ask(*board, words);
            continue;
        }
        if (command != "fail") pvs.live = words[2];
        if (command == "live") {
            board->live.refresh(board->client, clock);
        } else {
            if (command == "poll") {
                pvs.meters = words[3];
                pvs.panels = words[4];
            }
            board->logger.poll();
        }
        std::cout << flash.operations() << ' ' << flash.powered() << ' ' << board->logger.status().error.view() << '\n';
    }
}
