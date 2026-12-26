#pragma once

#include <algorithm>
#include <deque>
#include <vector>

#include "fixtures.hpp"
#include "solar/logger.hpp"

/// Only moves when a test or a request moves it.
class FakeClock final : public solar::Clock {
   public:
    static constexpr solar::Time kBuilt = 1'700'000'000;

    solar::Time now() const override { return time; }
    bool is_set() const override { return set_; }
    uint64_t uptime_ms() const override { return uptime; }
    std::optional<uint64_t> internet_age_ms() const override {
        return internet_ms ? std::optional(uptime - *internet_ms) : std::nullopt;
    }
    solar::Time built() const override { return kBuilt; }
    void set(solar::Time to) override {
        time = to;
        set_ = true;
    }

    void pass_ms(uint64_t ms) {
        uptime += ms;
        rest_ms_ += ms;
        time += static_cast<solar::Time>(rest_ms_ / 1000);
        rest_ms_ %= 1000;
    }
    void pass(int seconds) { pass_ms(seconds * uint64_t{1000}); }

    solar::Time time = 1'794'476'745;
    uint64_t uptime = 5'000;
    std::optional<uint64_t> internet_ms = 0;
    bool set_ = true;

   private:
    uint64_t rest_ms_ = 0;
};

class FakeLock final : public solar::Lock {
   public:
    void take() override { EXPECT(++taken == 1); }
    void give() override { EXPECT(--taken == 0); }
    int taken = 0;
};

struct Device {
    std::string serial = "ZT000000000000T0001";
    Vars vars;
    solar::Time clock_error = 0;
    bool login_works = true;
    bool cookie_in_body = false;
    /// Its sessions are called this and a number.
    std::string session_name = "s";
    int session = 0;
    /// Statuses for the next requests with a session; 0 answers normally and 1 with a cut reply.
    std::deque<int> next_statuses;
    /// Not 0: every request ends with this status.
    int always_status = 0;
    /// Not kOk: every request ends like this, without a reply.
    solar::Reply::Outcome outcome = solar::Reply::Outcome::kOk;
};

struct Request {
    std::string host;
    std::string path;
    std::string header;
    uint32_t step_ms;
    uint64_t at_ms;
};

/// PVSs at made-up addresses. It records every request and checks the rules that keep the password safe
/// with each one: only allowed paths, and a login only right after the same address reported the serial.
class FakePvs final : public solar::Transport, public solar::Scanner {
   public:
    FakePvs(FakeClock& clock, FakeLock& lock) : clock_(clock), lock_(lock) {}

    solar::Reply get(const solar::Host& host, const char* path, const char* header, uint32_t step_ms,
                     solar::BodySink& body) override {
        EXPECT(lock_.taken == 0);
        const Request request{std::string(host.view()), path, header, step_ms, clock_.uptime};
        check_rules(request);
        requests.push_back(request);
        clock_.pass_ms(100);
        solar::Reply reply;
        const auto found = devices.find(request.host);
        if (found == devices.end()) return reply;
        Device& device = found->second;
        reply.outcome = device.outcome;
        if (reply.outcome != solar::Reply::Outcome::kOk) return reply;
        const std::string text = answer(device, request, reply);
        reply.outcome = send(text, body);
        return reply;
    }

    bool next(bool restart, solar::Host& host) override {
        scans += restart;
        if (restart) scanned_ = 0;
        if (scanned_ == devices.size()) return false;
        host = solar::Host(std::next(devices.begin(), static_cast<long>(scanned_++))->first);
        return true;
    }

    std::vector<std::string> paths(size_t from = 0) const {
        std::vector<std::string> list;
        for (size_t i = from; i < requests.size(); ++i) list.push_back(requests[i].path);
        return list;
    }
    int logins() const {
        int count = 0;
        for (const Request& request : requests) count += request.path == solar::kLoginPath;
        return count;
    }

    std::map<std::string, Device> devices;
    std::vector<Request> requests;
    std::string wanted_serial = "ZT000000000000T0001";
    int scans = 0;

   private:
    void check_rules(const Request& request) const {
        EXPECT(solar::request_allowed(request.path));
        const bool login = request.path == solar::kLoginPath;
        const bool has_password = request.header.find("uthorization") != std::string::npos;
        EXPECT(login == has_password);
        if (!login) return;
        EXPECT(request.header == "Authorization: basic c3NtX293bmVyOlQwMDAx\r\n");
        EXPECT(!requests.empty());
        const Request& before = requests.back();
        EXPECT(before.path == solar::kIdentityPath && before.host == request.host);
        EXPECT(devices.at(request.host).serial == wanted_serial);
    }

    std::string answer(Device& device, const Request& request, solar::Reply& reply) {
        reply.status = device.always_status ? device.always_status : 200;
        if (device.always_status) return "<html>error</html>";
        if (request.path == solar::kIdentityPath) {
            return vars_reply({{"/sys/info/serialnum", device.serial},
                               {"/sys/info/model", device.vars["/sys/info/model"]},
                               {"/sys/info/sw_rev", device.vars["/sys/info/sw_rev"]}});
        }
        if (request.path == solar::kLoginPath) {
            if (!device.login_works) {
                reply.status = 401;
                return "{}";
            }
            const std::string session = device.session_name + std::to_string(++device.session);
            const bool fits = session.size() < sizeof reply.session;
            if (!device.cookie_in_body && fits) session.copy(reply.session, session.size());
            return R"({"session": ")" + session + "\"}";
        }
        const std::string session = device.session_name + std::to_string(device.session);
        int status = request.header == "Cookie: session=" + session + "\r\n" ? 200 : 401;
        if (!device.next_statuses.empty()) {
            status = device.next_statuses.front() ? device.next_statuses.front() : status;
            device.next_statuses.pop_front();
        }
        const Vars vars = matching(device, request.path);
        if (status == 1) return vars_reply(vars).substr(0, 60);
        reply.status = status == 200 && vars.empty() ? 400 : status;
        return reply.status == 200 ? vars_reply(vars) : R"({"status": 400, "description": "Bad request"})";
    }

    Vars matching(const Device& device, const std::string& path) const {
        const size_t start = path.find('=') + 1;
        const std::string wanted = path.substr(start, path.find('&') - start);
        Vars vars;
        for (const auto& [name, value] : device.vars) {
            if (name.rfind(wanted, 0) == 0) vars[name] = value;
        }
        const auto time = vars.find("/sys/livedata/time");
        if (time != vars.end()) time->second = std::to_string(clock_.time + device.clock_error);
        return vars;
    }

    static solar::Reply::Outcome send(std::string_view text, solar::BodySink& body) {
        constexpr size_t kPiece = 700;
        for (; !text.empty(); text.remove_prefix(std::min(kPiece, text.size()))) {
            if (!body.on_body(text.substr(0, kPiece))) return solar::Reply::Outcome::kStopped;
        }
        return solar::Reply::Outcome::kOk;
    }

    FakeClock& clock_;
    FakeLock& lock_;
    size_t scanned_ = 0;
};

/// The PVS of the fixtures: two panels, two meters and livedata.
inline Device fixture_device() {
    VarsMap sink;
    for (const char* name : {"pvs6.json", "livedata_pv_only.json"}) {
        solar::VarsParser parser(sink);
        EXPECT(parser.feed(fixture(name)));
    }
    Device device;
    device.vars = sink.vars;
    return device;
}
