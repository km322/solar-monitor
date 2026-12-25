#include "solar/web.hpp"

#include "fake_history.hpp"
#include "fake_pvs.hpp"
#include "fake_response.hpp"
#include "fake_roof.hpp"
#include "fake_store.hpp"

using solar::Dashboard;
using solar::Method;

namespace {

constexpr char kPage[] = "text/html; charset=utf-8";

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
    Dashboard dashboard{history, logger, live, clock, lock, sessions, settings, roof};

    Dashboard::Next ask(FakeResponse& response, Method method, std::string_view target, std::string_view body = {}) {
        solar::Request request;
        request.method = method;
        request.target = target;
        request.host = "solar-monitor.local";
        request.client = "192.168.1.20";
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
};

/// A browser that leaves before the first piece of an answer.
class LeavingBrowser final : public FakeResponse {
   public:
    bool write(std::string_view) override { return false; }
    void allow_more_time() override { ++days; }
    int days = 0;
};

void test_unset_clock() {
    Site site;
    site.clock.set_ = false;
    for (const char* path : {"/api/now", "/api/live", "/api/history", "/api/panels", "/api/panels/x"}) {
        EXPECT(site.get(path).status == 503);
    }
    EXPECT(site.get("/api/nothing").status == 404);
    EXPECT(site.get("/").status == 200);
    EXPECT(site.get("/api/session").body ==
           R"({"check": true, "pge": false, "live": true, "version": "1.2.3"})");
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

void test_signed_in_page() {
    Site site;
    EXPECT(site.get("/").body == "index.html");
    site.sessions.begin("family", "sun shine 42", {1});
    EXPECT(site.get("/").status == 303);
    FakeResponse response;
    site.ask(response, Method::kPost, "/login", "username=family&password=sun+shine+42");
    EXPECT(response.status == 303);

    solar::Request request;
    const solar::CookieText cookie = site.sessions.cookie(false, site.clock.now());
    request.target = "/";
    request.cookies = cookie.view().substr(0, cookie.view().find(';'));
    site.dashboard.answer(request, response);
    EXPECT(response.body == "index.html (signed in)");
}

/// After a power cut the board thinks it is 1970, when no old cookie seems to have ended.
void test_old_cookies_while_the_clock_is_not_set() {
    Site site;
    site.sessions.begin("family", "sun shine 42", {1});
    const auto status = [&site](const solar::CookieText& cookie, std::string_view target) {
        solar::Request request;
        request.target = target;
        request.host = "solar-monitor.local";
        request.cookies = cookie.view().substr(0, cookie.view().find(';'));
        FakeResponse response;
        site.dashboard.answer(request, response);
        return response.status;
    };
    const solar::CookieText old = site.sessions.cookie(true, site.clock.now());
    EXPECT(status(old, "/export/hours.csv") == 200);
    site.clock.set_ = false;
    site.clock.time = 12;
    EXPECT(status(old, "/export/hours.csv") == 303 && status(old, "/") == 303);
    EXPECT(status(old, "/api/now") == 503);
    EXPECT(status(site.sessions.cookie(false, 12), "/") == 200);
}

void test_sign_in_form_that_is_too_long() {
    Site site;
    site.sessions.begin("family", "sun shine 42", {1});
    FakeResponse response;
    site.ask(response, Method::kPost, "/login", "username=family&password=" + std::string(200, 'x'));
    EXPECT(response.status == 200 && response.type == kPage);
    EXPECT(response.body.find("Wrong username or password.") != std::string::npos);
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

    LeavingBrowser browser;
    site.ask(browser, Method::kGet, "/export/hours.csv");
    EXPECT(browser.days > 0 && browser.days < 10);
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
    test_unset_clock();
    test_connection_test_is_left_to_the_caller();
    test_signed_in_page();
    test_old_cookies_while_the_clock_is_not_set();
    test_sign_in_form_that_is_too_long();
    test_csv();
    test_roof();
}
