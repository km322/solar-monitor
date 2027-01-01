#include "solar/web.hpp"

#include "fake_card.hpp"
#include "fake_history.hpp"
#include "fake_pge.hpp"
#include "fake_pvs.hpp"
#include "fake_release.hpp"
#include "fake_response.hpp"
#include "fake_roof.hpp"
#include "fake_store.hpp"
#include "sim_flash.hpp"

using solar::Dashboard;
using solar::Method;

namespace {

constexpr char kPage[] = "text/html; charset=utf-8";

bool has(const std::string& text, std::string_view part) { return text.find(part) != std::string::npos; }

/// A dashboard with sign-in off until `sessions` begins.
struct Site {
    FakeClock clock;
    FakeLock lock;
    FakeStore store{lock};
    FakeHistory history;
    FakePvs pvs{clock, lock};
    solar::Readings readings;
    solar::PvsClient client{pvs, clock};
    solar::Logger logger{client, pvs, pvs, store, clock, readings, lock};
    solar::LiveFeed live{lock};
    solar::Sessions sessions;
    solar::DashboardSettings settings{solar::Text<64>("Test Home"),
                                      solar::TimeZone::find("America/Los_Angeles"), "1.2.3",
                                      "http://solar-monitor.local"};
    FakeRoof roof;
    FakeInternet internet{clock, lock};
    FakeSlots slots;
    solar::Updater updater{internet, slots, clock, lock, kFirmware};
    Dashboard dashboard{history, logger, live, clock, lock, sessions, settings, roof, updater};
    std::string cookies;

    /// The browser sends it back from now on.
    void keep(const solar::CookieText& cookie) { cookies = cookie.view().substr(0, cookie.view().find(';')); }

    Dashboard::Next ask(FakeResponse& response, Method method, std::string_view target, std::string_view body = {}) {
        solar::Request request;
        request.method = method;
        request.target = target;
        request.host = "solar-monitor.local";
        request.client = "192.168.1.20";
        request.cookies = cookies;
        request.body = body;
        const Dashboard::Next next = dashboard.answer(request, response);
        EXPECT(lock.taken == 0);
        return next;
    }
    FakeResponse get(std::string_view target) {
        FakeResponse response;
        EXPECT(ask(response, Method::kGet, target) == Dashboard::Next::kDone);
        return response;
    }
    FakeResponse post(std::string_view target, std::string_view form) {
        FakeResponse response;
        EXPECT(ask(response, Method::kPost, target, form) == Dashboard::Next::kDone);
        return response;
    }
    FakeResponse sign_in(std::string_view form) { return post("/login", form); }
};

/// A browser that leaves before the first piece of an answer. The lock must be free between the parts of a long one.
class LeavingBrowser final : public FakeResponse {
   public:
    explicit LeavingBrowser(const FakeLock& lock) : lock_(lock) {}
    bool write(std::string_view) override { return false; }
    void allow_more_time() override {
        EXPECT(lock_.taken == 0);
        ++parts;
    }
    int parts = 0;

   private:
    const FakeLock& lock_;
};

void test_unset_clock() {
    Site site;
    site.clock.set_ = false;
    for (const char* path :
         {"/api/now", "/api/live", "/api/history", "/api/panels", "/api/panels/x", "/api/timelapse"}) {
        EXPECT(site.get(path).status == 503);
    }
    EXPECT(site.get("/api/nothing").status == 404);
    EXPECT(site.get("/").status == 200);
    EXPECT(site.get("/api/session").body ==
           R"({"check": true, "pge": false, "live": true, "update": true, "settings": false, "version": "1.2.3"})");
    FakeResponse response;
    EXPECT(site.ask(response, Method::kPost, "/api/check") == Dashboard::Next::kRunCheck);
}

void test_connection_test_is_left_to_the_caller() {
    Site site;
    FakeResponse response;
    EXPECT(site.ask(response, Method::kPost, "/api/check") == Dashboard::Next::kRunCheck);
    EXPECT(response.status == 0);

    site.sessions.begin("family", "sun shine 42", {1});
    EXPECT(site.ask(response, Method::kPost, "/api/check") == Dashboard::Next::kDone);
    EXPECT(response.status == 401);
}

void test_update_button() {
    Site site;
    site.internet.release("");
    const auto press = [&site](const char* path, const char* form = "") {
        FakeResponse response;
        return std::pair(site.ask(response, Method::kPost, path, form), response);
    };
    auto [next, response] = press("/api/update/check");
    EXPECT(next == Dashboard::Next::kFindUpdate && response.status == 0);
    site.updater.check();
    EXPECT(has(site.get("/api/update").body, R"("latest": "1.3.0", "available": true, "step": null)"));
    EXPECT(press("/api/update/install").second.status == 409);
    EXPECT(press("/api/update/install", "version=1.2.9").second.status == 409);
    EXPECT(press("/api/update/install", "version=1.3.0").second.body == site.get("/api/update").body);
    EXPECT(has(site.get("/api/update").body, R"("step": "download")"));
    std::tie(next, response) = press("/api/update/check");
    EXPECT(next == Dashboard::Next::kDone && response.body == site.get("/api/update").body);

    site.sessions.begin("family", "sun shine 42", {1});
    EXPECT(site.get("/api/update").status == 401);
    for (const char* path : {"/api/update/check", "/api/update/install"}) EXPECT(press(path).second.status == 401);
}

void test_signed_in_page() {
    Site site;
    EXPECT(site.get("/").body == "index.html");
    site.sessions.begin("family", "sun shine 42", {1});
    EXPECT(site.get("/").status == 303);
    const solar::CookieText cookie = site.sessions.cookie(false, site.clock.now());
    const FakeResponse signed_in = site.sign_in("username=family&password=sun+shine+42");
    EXPECT(signed_in.status == 303);
    EXPECT(signed_in.headers == "Location: /\r\nSet-Cookie: " + std::string(cookie.view()) + "\r\n");
    site.keep(cookie);
    EXPECT(site.get("/").body == "index.html (signed in)");
}

void test_wrong_passwords_lock_the_browser_out() {
    constexpr char kWrong[] = "username=family&password=x";
    constexpr char kRight[] = "username=family&password=sun+shine+42";
    Site site;
    site.sessions.begin("family", "sun shine 42", {1});
    for (int i = 0; i < 4; ++i) EXPECT(site.sign_in(kWrong).status == 200);
    const FakeResponse fifth = site.sign_in(kWrong);
    EXPECT(fifth.status == 429);
    EXPECT(has(fifth.body, "Wrong username or password. Too many wrong tries. Try again in 15 minutes."));
    EXPECT(site.sign_in(kRight).status == 429);
    site.clock.pass(15 * 60);
    EXPECT(site.sign_in(kRight).status == 303);
}

/// After a power cut the board thinks it is 1970, when no old cookie seems to have ended.
void test_old_cookies_while_the_clock_is_not_set() {
    Site site;
    site.sessions.begin("family", "sun shine 42", {1});
    site.keep(site.sessions.cookie(true, site.clock.now()));
    EXPECT(site.get("/export/hours.csv").status == 200);
    site.clock.set_ = false;
    site.clock.time = 12;
    EXPECT(site.get("/export/hours.csv").status == 303 && site.get("/").status == 303);
    EXPECT(site.get("/api/now").status == 503);
    site.keep(site.sessions.cookie(false, 12));
    EXPECT(site.get("/").status == 200);
}

void test_sign_in_form_that_is_too_long() {
    Site site;
    site.sessions.begin("family", "sun shine 42", {1});
    const FakeResponse response = site.sign_in("username=family&password=" + std::string(200, 'x'));
    EXPECT(response.status == 200 && response.type == kPage);
    EXPECT(has(response.body, "Wrong username or password."));
}

void test_csv() {
    Site site;
    site.history.days.resize(400);
    for (size_t i = 0; i < site.history.days.size(); ++i) {
        solar::DayTotals& totals = site.history.days[i].totals;
        totals.start = 1'785'567'600 + static_cast<uint32_t>(i) * 86'400;
        totals.hours = 24;
        for (solar::HourRecord& hour : site.history.days[i].hours) hour.flags = solar::kHourSolar;
    }
    const FakeResponse whole = site.get("/export/hours.csv");
    EXPECT(whole.status == 200 && whole.type == "text/csv; charset=utf-8");
    EXPECT(whole.headers == "Content-Disposition: attachment; filename=\"solar-hours.csv\"\r\n");
    EXPECT(whole.body.substr(0, 6) == "start,");
    EXPECT(site.get("/export/other.csv").status == 404);

    LeavingBrowser browser(site.lock);
    site.ask(browser, Method::kGet, "/export/hours.csv");
    EXPECT(browser.parts > 0 && browser.parts < 10);
}

void test_timelapse() {
    Site site;
    const auto midnight = static_cast<uint32_t>(site.settings.zone->day_start(site.clock.now()));
    site.history.panels.resize(1);
    site.history.readings.resize(100);
    for (uint32_t i = 0; i < 100; ++i) {
        solar::ReadingRecord& reading = site.history.readings[i];
        reading.panel_count = 1;
        reading.panels[0].measured = reading.polled = midnight + i * solar::Timelapse::kFrameSeconds;
    }
    const FakeResponse whole = site.get("/api/timelapse?date=2999-01-01");
    EXPECT(whole.status == 200 && whole.type == "application/json" && whole.cache_control == "no-store");
    EXPECT(has(whole.body, "{\"t\": " + std::to_string(midnight + 99 * 300)));
    EXPECT(site.get("/api/timelapse?date=1999-12-31").status == 400);

    LeavingBrowser browser(site.lock);
    site.ask(browser, Method::kGet, "/api/timelapse");
    EXPECT(browser.parts > 0 && browser.parts < 50);
}

/// The flash no longer has the readings of that day.
void test_timelapse_from_the_card() {
    Site site;
    SimFlash flash(20);
    const solar::HistoryStore store(flash, *site.settings.zone);
    const solar::PollStatus polls;
    FakeCard card;
    const solar::CardCopy copy(card, store, polls, site.clock, *site.settings.zone, site.lock, "1.2.3");
    site.settings.card = &copy;
    site.history.gone_before = site.clock.now();
    card.mount();
    card.files["replay/2026/2026-11-10.json"] = R"({"panels": [], "frames": [{"t": 1}]})";
    const std::string kept = site.get("/api/timelapse?date=2026-11-10").body;
    EXPECT(kept.rfind(R"({"date": "2026-11-10", )", 0) == 0);
    EXPECT(has(kept, R"("next": null, "scale": {"power_w_max": null, "today_kwh_max": null}, "panels": [], )"
                     R"("frames": [{"t": 1}]})"));
    EXPECT(has(site.get("/api/timelapse?date=2026-11-09").body, R"("panels": [], "frames": [], "scale": )"));
}

/// tools/contract_test.py goes through all the steps.
void test_the_check_against_pge() {
    Site site;
    EXPECT(site.get("/api/pge").status == 404 && site.post("/api/pge/sync", "").status == 404);
    EXPECT(has(site.get("/api/now").body, R"("pge_check": null)"));

    FakePge pge;
    const solar::PgeLogin login{"jo", "pass", ""};
    FakePgeStore store;
    FakePgeRoom room(pge, site.clock, login);
    solar::PgeSync sync(room, store, site.history, *site.settings.zone, site.clock, site.lock);
    site.settings.pge = &sync;
    EXPECT(has(site.get("/api/session").body, R"("pge": true)"));
    EXPECT(has(site.get("/api/now").body, R"("pge_check": {"days": 7)"));
    EXPECT(has(site.post("/api/pge/sync", "").body, R"({"status": {"state": "running")"));
    EXPECT(site.post("/api/pge/mfa", "code=123456").status == 409);
    sync.work(false);
    EXPECT(has(site.get("/api/pge").body, R"("summary": {"first": )"));
    EXPECT(site.get("/api/timelapse").status == 200);

    site.clock.set_ = false;
    EXPECT(site.post("/api/pge/sync", "").status == 503 && sync.state() == solar::PgeSync::State::kIdle);
    site.clock.set_ = true;
    site.sessions.begin("family", "sun shine 42", {1});
    EXPECT(site.post("/api/pge/sync", "").status == 401 && site.get("/api/pge").status == 401);
}

void test_roof() {
    constexpr char kNothing[] = R"({"layout": null})";
    constexpr char kEmpty[] = R"({"layout": {"sections": []}})";
    Site site;
    const auto post = [&site](std::string_view body, std::string_view type = "application/json") {
        solar::Request request;
        request.method = Method::kPost;
        request.target = "/api/roof";
        request.content_type = type;
        request.body = body;
        FakeResponse response;
        EXPECT(site.dashboard.answer(request, response) == Dashboard::Next::kDone);
        return response;
    };
    EXPECT(site.get("/api/roof").body == kNothing);
    EXPECT(post(kEmpty).body == kEmpty);
    EXPECT(site.get("/api/roof").body == kEmpty);
    EXPECT(post("{}").status == 400);
    EXPECT(post(kNothing, "text/plain").status == 415);
    EXPECT(post(kEmpty, "Application/JSON ; charset=utf-8").status == 200);
    EXPECT(site.roof.writes == 1);

    site.sessions.begin("family", "sun shine 42", {1});
    EXPECT(post(kNothing).status == 401 && site.get("/api/roof").status == 401);
    site.sessions.begin("", "", {1});

    site.roof.broken = true;
    EXPECT(post(kNothing).status == 500);
    site.roof.broken = false;
    EXPECT(site.get("/api/roof").body == kEmpty);
    EXPECT(post(R"({"layout":null})").body == kNothing && site.roof.text.empty());

    site.roof.text = "damaged";
    EXPECT(site.get("/api/roof").body == kNothing);
}

}

int main() {
    test_the_check_against_pge();
    test_unset_clock();
    test_connection_test_is_left_to_the_caller();
    test_update_button();
    test_signed_in_page();
    test_wrong_passwords_lock_the_browser_out();
    test_old_cookies_while_the_clock_is_not_set();
    test_sign_in_form_that_is_too_long();
    test_csv();
    test_timelapse();
    test_timelapse_from_the_card();
    test_roof();
}
