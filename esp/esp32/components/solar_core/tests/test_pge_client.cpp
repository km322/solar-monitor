#include <algorithm>
#include <random>
#include <string>
#include <vector>

#include "expect.hpp"
#include "fake_pge.hpp"
#include "fake_pvs.hpp"

using namespace solar;
using Result = PgeClient::Result;
using Steps = std::vector<std::string>;

namespace {

/// 2026-11-12 11 AM in Los Angeles.
constexpr Time kNow = 1'794'510'000;
constexpr Time kMidnight = 1'794'384'000;

struct World {
    World() { clock.time = kNow; }
    Result pull() { return client.pull(kNow - kDaySeconds); }
    std::string problem() const { return std::string(client.problem()); }
    std::string& body(const std::string& step) { return pge.answers[step].body; }

    FakePge pge;
    FakeClock clock;
    PgeLogin login{"jo", "p&ss w\"rd", ""};
    PgeClient client{pge, clock, login};
};

bool contains(std::string_view text, std::string_view part) { return text.find(part) != text.npos; }

void test_a_pull() {
    World world;
    EXPECT(world.pull() == Result::kOk);
    EXPECT((world.pge.steps() == Steps{"login", "frontdoor", "home", "home", "generateToken", "copyToSessionCacheForUser",
                                       "token page", "getSessionCacheVarLWC", "customers", "cost", "usage", "registers"}));
    const PgeHours& hours = world.client.hours();
    EXPECT(hours.net(kMidnight) == 1'500'000 && hours.net(kMidnight + kHourSeconds) == -250'000);
    EXPECT(!hours.net(kMidnight + 2 * kHourSeconds));
}

/// A new home's first day is asked for alone, and has only zeros until PG&E publishes it.
void test_a_day_that_is_not_published_yet() {
    World world;
    world.body("usage") = R"({"reads": [
        {"startTime": "2026-11-11T02:00:00.000-08:00", "endTime": "2026-11-11T03:00:00.000-08:00",
         "consumption": {"value": 0}}]})";
    world.body("cost") = R"({"reads": []})";
    world.body("registers") = R"({"data": {"billingAccountByAuthContext": {"serviceAgreementsConnection": {"edges": [
        {"node": {"utilityId": "2222222222", "serviceType": "ELECTRICITY", "servicePointsConnection": {"edges": [
            {"node": {"uuid": "p-1", "registers": [{"serviceQuantityIdentifier": "DELIVERED", "unitOfMeasure": "KWH"},
                {"serviceQuantityIdentifier": "RECEIVED", "unitOfMeasure": "KWH"}]}}]}}}]}}}})";
    EXPECT(world.pull() == Result::kOk);
    EXPECT(world.pge.asked.back().step == "register reads" && world.pge.steps().rbegin()[1] == "registers");
    EXPECT(contains(world.pge.asked.back().body, "2026-11-11T02:00:00-08:00/2026-11-11T03:00:00-08:00"));
    EXPECT(!world.client.hours().net(kMidnight + 2 * kHourSeconds));

    world.pge.asked.clear();
    std::string& usage = world.body("usage");
    usage.replace(usage.find("2026-11-11T03"), 4, "2037");
    EXPECT(world.pull() == Result::kOk);
    EXPECT(contains(world.pge.asked.back().body, "/2026-11-12T12:00:00-08:00"));
    EXPECT(world.pge.steps().rbegin()[1] == "registers");
}

void test_secrets_go_only_where_they_belong() {
    World world;
    world.pull();
    for (const FakePge::Asked& asked : world.pge.asked) {
        const bool at_opower = asked.url.rfind("https://pge.opower.com/ei/", 0) == 0;
        EXPECT(at_opower || asked.url.rfind("https://myaccount.pge.com/", 0) == 0);
        EXPECT(contains(asked.headers, "authorization: Bearer token1\r\n") == at_opower);
        EXPECT(contains(asked.body, "p%26ss+w%5C%22rd") == (asked.step == "login"));
        EXPECT(contains(asked.headers, "BrowserId=b1") == (!at_opower && asked.step != "login"));
        EXPECT(contains(asked.headers, "Cookie: LB=o1\r\n") == (at_opower && asked.step != "customers"));
        EXPECT(!contains(asked.url, "token1") && !contains(asked.url, "ss+w"));
    }
}

void test_a_page_that_leads_to_another_host() {
    World world;
    world.pge.answers["frontdoor"].headers[0].second = "https://login.example.com/next?x=1#part";
    world.pge.answers["elsewhere"] = {302, "", {{"location", "//myaccount.pge.com/myaccount/s/"}, {"set-cookie", "sid=bad; domain=.pge.com"}}};
    EXPECT(world.pull() == Result::kOk);
    const FakePge::Asked& asked = world.pge.asked[2];
    EXPECT(asked.url == "https://login.example.com/next?x=1");
    EXPECT(!contains(asked.headers, "Cookie") && !contains(asked.headers, "Bearer") && asked.body.empty());
    EXPECT(contains(world.pge.asked[3].headers, "sid=s1") && !contains(world.pge.asked[3].headers, "bad"));
}

void test_a_next_page_named_in_part() {
    const std::pair<const char*, const char*> pages[] = {
        {"/myaccount/s/?startURL=https://myaccount.pge.com/myaccount/s/",
         "https://myaccount.pge.com/myaccount/s/?startURL=https://myaccount.pge.com/myaccount/s/"},
        {"?x=1", "https://myaccount.pge.com/frontdoor?x=1"},
        {"next?x=1", "https://myaccount.pge.com/next?x=1"}};
    for (const auto& [location, url] : pages) {
        World world;
        world.pge.answers["frontdoor"].headers[0].second = location;
        world.pull();
        EXPECT(world.pge.asked.size() > 2 && world.pge.asked[2].url == url);
    }
}

void test_addresses_that_are_refused() {
    for (const char* address : {"http://myaccount.pge.com/a", "https://pge.com.example.com/a", "https://examplepge.com/", "https://",
                                "https://me@myaccount.pge.com/", "https://myaccount.pge.com\\@example.com/"}) {
        World world;
        world.body("login") = FakePge::apex(R"({"retMessage": ")" + std::string(address[8] == '\\' ? "" : address) + "\"}");
        EXPECT(world.pull() != Result::kOk && world.pge.asked.size() == 1);
    }
    World world;
    world.pge.answers["frontdoor"].headers[0].second = "http://myaccount.pge.com/myaccount/s/";
    EXPECT(world.pull() == Result::kFailed && world.pge.asked.size() == 2);
}

void test_pages_without_an_end() {
    World world;
    world.pge.answers["frontdoor"].headers[0].second = "/frontdoor";
    EXPECT(world.pull() == Result::kFailed && world.pge.asked.size() == 11);
    EXPECT(world.problem() == "PG&E's pages lead from one to the next without an end");
}

void test_a_post_is_never_sent_on() {
    for (const int status : {302, 307, 308}) {
        World world;
        world.pge.answers["login"] = {status, "", {{"Location", "https://myaccount.pge.com/myaccount/s/"}}};
        EXPECT(world.pull() == Result::kFailed && world.pge.asked.size() == 1);
    }
}

void test_a_code() {
    World world;
    world.body("login") = FakePge::apex(
        R"({"retMessage": "verifymfa :", "retencrUsrname": "user1", "encryptedTFT": "tft1", "EmailVal": "j**@example.com"})");
    world.body("handleChoiceofMFA") = FakePge::apex(R"({"retMessage": "Success"})");
    world.body("verifySignInCode") = FakePge::apex(R"({"returnResponse": "Invalid"})");
    EXPECT(world.pull() == Result::kNeedsCode);
    EXPECT(contains(world.pge.asked[0].body, "%22browsercookie%22%3A%22null%22"));
    EXPECT(world.client.option_label(PgeOption::kEmail) == "j**@example.com");
    EXPECT(world.client.option_label(PgeOption::kPhone).empty());
    EXPECT(world.client.choose(PgeOption::kEmail) == Result::kOk);
    EXPECT(contains(world.pge.asked[1].body, "%22selectedChoice%22%3A%22Email%22"));
    EXPECT(world.client.submit("1234") == Result::kRejected);
    world.body("verifySignInCode") = FakePge::apex(
        R"({"returnResponse": "SUCCESS", "wrapperObj": {"retencrUsrname": "user2", "encryptedKey": "key2"}})");
    EXPECT(world.client.submit("123456") == Result::kOk);
    EXPECT(contains(world.pge.asked[3].body, "%22encToken%22%3A%22tft1%22"));
    EXPECT(world.client.login_data().browser_cookie.view() == "user2");

    world.pge.answers["login"] = FakePge().answers["login"];
    EXPECT(world.pull() == Result::kOk);
    EXPECT(contains(world.pge.asked[4].body, "%22browsercookie%22%3A%22user2%22%2C%22validationCookie%22%3A%22key2%22"));
}

void test_what_pge_says_to_a_wrong_password() {
    World world;
    world.body("login") = FakePge::apex(R"({"retMessage": "No such login."})");
    EXPECT(world.pull() == Result::kRejected && world.problem() == "No such login.");
    world.body("login") = FakePge::apex("null", "ERROR");
    EXPECT(world.pull() == Result::kRejected);
}

void test_choosing_an_account() {
    struct Case {
        const char* account;
        Result result;
        const char* used;
    };
    for (const Case& wanted : {Case{"", Result::kOk, "a-1234567890"},
                               Case{"1234567890", Result::kOk, "a-1234567890"},
                               Case{"12345-678 91", Result::kOk, "a-1234567891"},
                               Case{"91", Result::kOk, "a-1234567891"},
                               Case{"12345", Result::kNothingToRead, ""},
                               Case{"0", Result::kNothingToRead, ""}}) {
        World world;
        world.login.account = wanted.account;
        world.body("customers") = FakePge::customers({{"7777777777", "GAS", "DAY"},
                                                      {"1234567890", "ELEC", "HOUR"},
                                                      {"1234567891", "ELEC", "QUARTER_HOUR"},
                                                      {"5555555550", "ELEC", "HOUR"}});
        EXPECT(world.pull() == wanted.result);
        if (wanted.result == Result::kOk) EXPECT(contains(world.pge.asked[9].url, wanted.used));
        if (wanted.result != Result::kOk) EXPECT(contains(world.problem(), "end in 7890, 7891, 5550)"));
    }
    World daily;
    daily.body("customers") = FakePge::customers({{"1234567890", "ELEC", "DAY"}});
    EXPECT(daily.pull() == Result::kNothingToRead && contains(daily.problem(), "only daily readings for account ending 7890"));
    World gas;
    gas.body("customers") = FakePge::customers({{"1234567890", "GAS", "DAY"}});
    EXPECT(gas.pull() == Result::kNothingToRead);
}

void test_an_account_without_a_number() {
    const auto pull = [](const char* number) {
        World world;
        std::string& body = world.body("customers");
        body = FakePge::customers({{"7777777777", "GAS", "DAY"}, {"1234567890", "ELEC", "HOUR"}});
        const std::string quoted = '"' + std::string(number) + '"';
        body.replace(body.find(quoted), quoted.size(), "null");
        return world.pull();
    };
    EXPECT(pull("7777777777") == Result::kOk);
    EXPECT(pull("1234567890") == Result::kFailed);
}

/// The token is in a request twice: as a cookie and in the form.
void test_long_cookies() {
    World world;
    world.pge.answers["home"].headers = {
        {"Set-Cookie", "__Host-ERIC_PROD-1=" + std::string(1000, 'a') + "; path=/; secure"},
        {"Set-Cookie", "b=" + std::string(1500, 'b')},
        {"Set-Cookie", "c=" + std::string(1500, 'c')}};
    EXPECT(world.pull() == Result::kOk);
}

void test_signed_out_once() {
    World world;
    world.pge.answers["cost"].status = world.pge.answers["usage"].status = 401;
    EXPECT(world.pull() == Result::kFailed);
    EXPECT(world.problem() == "pge.opower.com answered with error 401");
    const Steps steps = world.pge.steps();
    EXPECT(std::count(steps.begin(), steps.end(), "login") == 2 && std::count(steps.begin(), steps.end(), "cost") == 2);
}

void test_failures() {
    struct Case {
        const char* step;
        FakePge::Answer answer;
        const char* problem;
    };
    for (const Case& failing :
         {Case{"login", {503, "", {}}, "myaccount.pge.com answered with error 503"},
          Case{"home", {0, "", {}, Outcome::kUnreachable}, "no connection to myaccount.pge.com"},
          Case{"customers", {0, "", {}, Outcome::kTlsFailed}, "no secure connection to pge.opower.com"},
          Case{"login", {0, "", {}, Outcome::kTooSlow}, "no answer in time"},
          Case{"login", {0, "", {}, Outcome::kStopped}, "the board has too little free memory"},
          Case{"login", {200, "{}", {}}, "PG&E answered without a result for login"},
          Case{"login", {200, "<html>", {}}, "an unexpected reply from myaccount.pge.com"},
          Case{"token page", {200, "let tokenFromApex = '';", {}}, "PG&E's page about energy use did not open Opower"},
          Case{"home", {200, "", {}}, "PG&E's pages did not open after the sign-in"},
          Case{"login",
               {200, FakePge::apex(R"({"retMessage": "https://)" + std::string(3000, 'x') + "\"}"), {}},
               "PG&E's answer is longer than this board can keep"},
          Case{"login",
               {200, "{}", {{"Set-Cookie", "a=" + std::string(3000, 'x')}, {"Set-Cookie", "b=" + std::string(3000, 'x')}}},
               "PG&E sent more cookies than this board can keep"}}) {
        World world;
        world.pge.answers[failing.step] = failing.answer;
        EXPECT(world.pull() == Result::kFailed);
        EXPECT(world.problem() == failing.problem);
    }
}

void test_a_step_has_three_minutes() {
    static FakeClock* clock;
    World world;
    clock = &world.clock;
    world.pge.on_ask = [] { clock->pass(40); };
    EXPECT(world.pull() == Result::kFailed && world.pge.asked.size() == 5);
    EXPECT(world.problem() == "no answer within 180 seconds");
}

/// A reply that ends early counts only if all that is needed had come. Without the prices there is still the usage.
void test_replies_cut_anywhere() {
    const FakePge whole;
    for (const auto& [step, answer] : whole.answers) {
        size_t needed = 0;
        if (step == "login" || step == "generateToken" || step == "copyToSessionCacheForUser") {
            needed = answer.body.find(R"(, {"state": "warning")");
        }
        if (step == "token page") needed = answer.body.rfind('\'') + 1;
        if (step == "customers") needed = answer.body.rfind(']') + 1;
        for (size_t size = 0; size < answer.body.size(); ++size) {
            World world;
            world.pge.piece_bytes = 1 + size % 50;
            world.body(step).resize(size);
            const Result result = world.pull();
            EXPECT(result == (size < needed ? Result::kFailed : Result::kOk));
            if (result != Result::kOk) continue;
            const std::optional<Micro> net = world.client.hours().net(kMidnight);
            EXPECT(net == 1'500'000 || (step == "cost" && !net));
        }
    }
}

void test_replies_changed_at_random() {
    std::mt19937 random(5);
    constexpr std::string_view kLikely = "{}[]\",:\\u0-.9T'%/";
    const FakePge whole;
    for (int round = 0; round < 20'000; ++round) {
        World world;
        world.pge.piece_bytes = 1 + random() % 300;
        auto changed = world.pge.answers.begin();
        std::advance(changed, random() % world.pge.answers.size());
        std::string& body = changed->second.body;
        for (int i = 0; i < 3 && !body.empty(); ++i) {
            body[random() % body.size()] = random() % 2 ? kLikely[random() % kLikely.size()] : static_cast<char>(random());
        }
        if (random() % 4 == 0) {
            for (auto& [name, value] : changed->second.headers) {
                if (!value.empty()) value[random() % value.size()] = static_cast<char>(random());
            }
        }
        if (world.pull() == Result::kOk) world.client.hours().net(kMidnight);
        for (const FakePge::Asked& asked : world.pge.asked) {
            const bool at_opower = asked.url.rfind("https://pge.opower.com/ei/", 0) == 0;
            EXPECT(at_opower || !contains(asked.headers, "Bearer"));
            EXPECT(at_opower || contains(asked.url, "https://myaccount.pge.com/") || asked.body.empty());
        }
    }
}

}

int main() {
    test_a_pull();
    test_a_day_that_is_not_published_yet();
    test_secrets_go_only_where_they_belong();
    test_a_page_that_leads_to_another_host();
    test_a_next_page_named_in_part();
    test_addresses_that_are_refused();
    test_pages_without_an_end();
    test_a_post_is_never_sent_on();
    test_a_code();
    test_what_pge_says_to_a_wrong_password();
    test_choosing_an_account();
    test_an_account_without_a_number();
    test_long_cookies();
    test_signed_out_once();
    test_failures();
    test_a_step_has_three_minutes();
    test_replies_cut_anywhere();
    test_replies_changed_at_random();
}
