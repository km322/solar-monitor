#include <optional>
#include <string>

#include "expect.hpp"
#include "fake_history.hpp"
#include "fake_pge.hpp"
#include "fake_pvs.hpp"
#include "made_history.hpp"

using namespace solar;
using State = PgeSync::State;

namespace {

constexpr Date kToday{2026, 11, 12};
constexpr Date kTomorrow{2026, 11, 13};
constexpr char kWantsCode[] =
    R"({"retMessage": "verifymfa :", "retencrUsrname": "user1", "encryptedTFT": "tft1", "EmailVal": "j**@example.com", "PhoneVal": " "})";

struct World {
    World() {
        clock.time = minutes_into(kToday, 11 * 60);
        history.reading = StoredReading{clock.time, {}};
        restart();
    }
    void restart() {
        room.close();
        sync.emplace(room, store, history, los_angeles(), clock, lock);
    }
    void answer(const std::string& step, const std::string& returned) {
        pge.answers[step] = {200, FakePge::apex(returned), {}};
    }
    void want_code() {
        answer("login", kWantsCode);
        answer("handleChoiceofMFA", R"({"retMessage": "success"})");
        answer("verifySignInCode",
               R"({"returnResponse": "Success", "wrapperObj": {"retencrUsrname": "user2", "encryptedKey": "key2"}})");
    }
    /// What the dashboard asks for, done at once.
    void pull() {
        sync->pull();
        EXPECT(sync->state() == State::kRunning);
        sync->work(false);
    }
    PgeSync::Answer choose(std::string_view option) {
        const PgeSync::Answer answer = sync->choose(option);
        sync->work(false);
        return answer;
    }
    PgeSync::Answer submit(std::string_view code) {
        const PgeSync::Answer answer = sync->submit(code);
        sync->work(false);
        return answer;
    }
    std::string_view error() const { return sync->status().last_error.view(); }
    std::optional<Micro> stored(int minutes) const {
        PgeHours hours;
        sync->read_hours(hours);
        return hours.net(minutes_into({2026, 11, 11}, minutes));
    }

    FakePge pge;
    FakeClock clock;
    FakeLock lock;
    FakeHistory history;
    PgeLogin login{"jo", "pass", ""};
    FakePgeStore store;
    FakePgeRoom room{pge, clock, login};
    std::optional<PgeSync> sync;
};

void test_a_pull() {
    World world;
    EXPECT(world.sync->state() == State::kIdle && world.sync->status().last_attempt == 0 && !world.stored(0));
    world.pull();
    EXPECT(world.sync->state() == State::kIdle && world.error().empty());
    EXPECT(world.sync->status().last_sync == world.clock.time && world.sync->status().last_attempt == world.clock.time);
    EXPECT(world.stored(0) == 1'500'000 && world.stored(60) == -250'000 && !world.room.client);
    world.restart();
    EXPECT(world.sync->status().last_sync == world.clock.time && world.stored(0) == 1'500'000);
}

void test_hours_of_earlier_pulls_stay() {
    World world;
    world.pull();
    world.pge.answers["cost"].body = R"({"reads": [{"startTime": "2026-11-11T01:00:00.000-08:00",
        "endTime": "2026-11-11T02:00:00.000-08:00", "value": 7}]})";
    world.pull();
    EXPECT(world.stored(0) == 1'500'000 && world.stored(60) == 7'000'000);
}

void test_the_daily_pull() {
    World world;
    world.sync->work(false);
    EXPECT(world.pge.asked.empty());
    world.clock.set_ = false;
    world.sync->work(true);
    EXPECT(world.pge.asked.empty());
    world.clock.set_ = true;
    world.sync->work(true);
    const Time first = world.clock.time;
    EXPECT(world.sync->status().last_sync == first);

    world.clock.time = minutes_into(kTomorrow, 6 * 60) - 1;
    world.sync->work(true);
    EXPECT(world.sync->status().last_attempt == first);
    world.clock.time = first + PgeSync::kDailyGapSeconds - 1;
    world.sync->work(true);
    EXPECT(world.sync->status().last_attempt == first);
    ++world.clock.time;
    world.sync->work(true);
    EXPECT(world.sync->status().last_attempt == world.clock.time);

    world.clock.time -= 30 * kDaySeconds;
    world.sync->work(true);
    EXPECT(world.sync->status().last_attempt == world.clock.time);
}

void test_what_is_asked_of_pge() {
    World world;
    world.pull();
    const std::string& url = world.pge.asked[9].url;
    EXPECT(url.find("startDate=2026-10-18T00:00:00-07:00&endDate=2026-11-13T00:00:00-08:00") != url.npos);
    EXPECT(world.pge.asked[10].url.find("startDate=2026-09-28T00:00:00-07:00&endDate=2026-10-17") != url.npos);

    World new_home;
    DayRecord day;
    day.totals.start = static_cast<uint32_t>(minutes_into({2026, 11, 10}, 0));
    day.totals.hours = 24;
    day.hours[9].flags = kHourGrid;
    new_home.history.days = {day};
    new_home.pull();
    EXPECT(new_home.pge.asked[9].url.find("startDate=2026-11-10T00:00:00-08:00") != url.npos);
}

void test_a_code() {
    World world;
    world.want_code();
    EXPECT(world.choose("Email").status == 409 && world.submit("123456").status == 409 && world.pge.asked.empty());
    world.pull();
    EXPECT(world.sync->state() == State::kChoose && world.sync->status().last_sync == 0);
    EXPECT(world.sync->option_label(PgeOption::kEmail) == "j**@example.com");
    EXPECT(world.sync->option_label(PgeOption::kPhone) == "Phone");
    EXPECT(world.choose("Fax").status == 400 && world.submit("123456").status == 409);
    EXPECT(world.choose("Email").status == 200);
    EXPECT(world.sync->state() == State::kCode && world.choose("Email").status == 409);
    for (const char* code : {"", "123", "12345678901", "12 34a", "-1234", "\xC2\xA0" "123456"}) {
        EXPECT(world.submit(code).status == 400);
    }

    EXPECT(world.sync->submit(" 123 456\t").status == 200);
    EXPECT(world.sync->state() == State::kRunning && world.sync->submit("123456").status == 409);
    world.pge.answers["login"] = FakePge().answers["login"];
    world.sync->work(false);
    EXPECT(world.pge.steps().back() == "verifySignInCode" && world.sync->state() == State::kRunning);
    EXPECT(world.pge.asked.back().body.find("123456") != std::string::npos);
    world.sync->work(false);
    EXPECT(world.sync->state() == State::kIdle && world.stored(0) == 1'500'000 && !world.room.client);

    world.restart();
    world.pull();
    EXPECT(world.pge.asked.back().step == "registers");
    bool login_had_the_data = false;
    for (const FakePge::Asked& asked : world.pge.asked) {
        login_had_the_data = asked.step == "login" ? asked.body.find("key2") != std::string::npos : login_had_the_data;
    }
    EXPECT(login_had_the_data);
}

void test_a_wrong_code_and_one_that_never_comes() {
    World world;
    world.want_code();
    world.pull();
    world.choose("Email");
    world.answer("verifySignInCode", R"({"returnResponse": "Invalid"})");
    EXPECT(world.submit("123456").status == 200);
    EXPECT(world.sync->state() == State::kCode && world.error().find("That code didn't work.") == 0);
    EXPECT(world.sync->status().rejections == 0);
    world.clock.pass(PgeSync::kCodeWaitSeconds - 1);
    world.sync->work(false);
    EXPECT(world.sync->state() == State::kCode);
    world.clock.pass(1);
    world.sync->work(true);
    EXPECT(world.sync->state() == State::kIdle && world.error().find("The code request timed out.") == 0);
    EXPECT(!world.room.client);
}

void test_the_daily_pull_never_asks_for_a_code() {
    World world;
    world.want_code();
    world.sync->work(true);
    EXPECT(world.pge.steps() == std::vector<std::string>{"login"});
    EXPECT(world.sync->state() == State::kIdle && world.sync->status().needs_code && !world.room.client);
    world.clock.pass(3 * kDaySeconds);
    world.restart();
    world.sync->work(true);
    EXPECT(world.pge.asked.size() == 1);
    world.pull();
    EXPECT(world.sync->state() == State::kChoose);
    world.sync->work(true);
    EXPECT(world.pge.asked.size() == 2);
}

void test_a_right_code_is_remembered_before_the_hours_come() {
    World world;
    world.want_code();
    world.sync->work(true);
    world.pull();
    world.choose("Email");
    world.submit("123456");
    EXPECT(!world.sync->status().needs_code);
    world.restart();
    world.answer("login", R"({"retMessage": "https://myaccount.pge.com/frontdoor?sid=1"})");
    world.clock.pass(PgeSync::kDailyGapSeconds);
    world.sync->work(true);
    EXPECT(world.sync->status().last_sync == world.clock.time);
}

void test_an_update_ends_a_sign_in() {
    World world;
    world.sync->cancel();
    EXPECT(world.error().empty() && world.store.writes == 0);
    world.want_code();
    world.pull();
    EXPECT(world.sync->choose("Email").status == 200);
    world.sync->cancel();
    world.sync->work(false);
    EXPECT(world.sync->state() == State::kIdle && world.error().find("The code request timed out.") == 0);
    EXPECT(!world.room.client && world.pge.asked.size() == 1);
}

void test_two_rejections_pause_it() {
    World world;
    world.answer("login", R"({"retMessage": "Hello jo, your password is wrong."})");
    world.sync->work(true);
    EXPECT(!world.sync->paused() && world.error().find("PG&E did not accept the username or password.") == 0);
    EXPECT(world.error().find("jo,") == std::string_view::npos);
    world.restart();
    world.clock.pass(PgeSync::kDailyGapSeconds);
    world.sync->work(true);
    EXPECT(world.sync->paused() && world.pge.asked.size() == 2);
    world.restart();
    world.clock.pass(5 * kDaySeconds);
    world.sync->work(true);
    EXPECT(world.sync->paused() && world.pge.asked.size() == 2);
    world.pull();
    EXPECT(world.sync->paused() && world.pge.asked.size() == 3);
    world.pge.answers["login"] = FakePge().answers["login"];
    world.pull();
    EXPECT(!world.sync->paused() && world.error().empty());
}

void test_failures() {
    World world;
    world.room.is_free = false;
    world.sync->work(true);
    EXPECT(world.error().find("The board has too little free memory") == 0);
    EXPECT(world.sync->status().last_attempt == 0 && world.sync->state() == State::kIdle);
    const int writes = world.store.writes;
    world.sync->work(true);
    EXPECT(world.store.writes == writes);

    world.room.is_free = true;
    world.pge.answers["login"].status = 503;
    world.sync->work(true);
    EXPECT(world.error() == "Could not reach PG&E (myaccount.pge.com answered with error 503). Try again later.");
    world.pge.answers["login"].status = 200;
    world.pge.answers["customers"].body = FakePge::customers({{"1234567890", "GAS", "DAY"}});
    world.pull();
    EXPECT(world.error() == "PG&E shows no electric account for this pge.com login.");
    EXPECT(world.sync->status().last_sync == 0 && !world.room.client);

    world.pge.answers["customers"] = FakePge().answers["customers"];
    world.store.works = false;
    world.pull();
    EXPECT(world.error() == "The board could not save PG&E's hours. Try again later.");
}

void test_another_pull_while_one_runs() {
    static World* world;
    World here;
    world = &here;
    here.pge.on_ask = [] {
        EXPECT(world->lock.taken == 0);
        const Guard guard(world->lock);
        EXPECT(world->sync->state() == State::kRunning);
        world->sync->pull();
        EXPECT(world->sync->choose("Email").status == 409);
    };
    here.pull();
    const size_t asked = here.pge.asked.size();
    here.sync->work(false);
    EXPECT(here.sync->state() == State::kIdle && here.pge.asked.size() == asked);
}


void test_a_choice_while_the_wait_ends() {
    static World* world;
    World here;
    world = &here;
    here.want_code();
    here.pull();
    here.clock.pass(PgeSync::kCodeWaitSeconds);
    here.room.on_close = [] {
        const Guard guard(world->lock);
        EXPECT(world->sync->choose("Email").status == 409);
    };
    here.sync->work(false);
    here.sync->work(false);
    EXPECT(here.sync->state() == State::kIdle && here.pge.asked.size() == 1);
}

}

int main() {
    test_a_pull();
    test_hours_of_earlier_pulls_stay();
    test_the_daily_pull();
    test_what_is_asked_of_pge();
    test_a_code();
    test_a_wrong_code_and_one_that_never_comes();
    test_the_daily_pull_never_asks_for_a_code();
    test_a_right_code_is_remembered_before_the_hours_come();
    test_an_update_ends_a_sign_in();
    test_two_rejections_pause_it();
    test_failures();
    test_another_pull_while_one_runs();
    test_a_choice_while_the_wait_ends();
}
