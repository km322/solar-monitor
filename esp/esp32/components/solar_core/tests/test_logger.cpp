#include "expect.hpp"
#include "fake_history.hpp"
#include "fake_pge.hpp"
#include "fake_pvs.hpp"
#include "fake_store.hpp"
#include "made_history.hpp"
#include "sim_flash.hpp"
#include "solar/history_store.hpp"
#include "solar/logger.hpp"

using namespace solar;

namespace {

const std::string kHost = "192.168.1.50";
const std::string kNewHost = "192.168.1.77";

struct World {
    explicit World(const char* configured = kHost.c_str()) {
        pvs.devices[kHost] = fixture_device();
        logger.begin(Host(configured), Serial("T0001"));
    }

    Device& device() { return pvs.devices.begin()->second; }
    std::string error() const { return std::string(logger.status().error.view()); }

    /// Runs the PVS task for that long. The uptime of each poll's first request is in `polls_ms`.
    void run(int seconds, bool home_open = false) {
        const uint64_t end = clock.uptime + seconds * uint64_t{1000};
        while (clock.uptime < end) {
            if (home_open) live.read(clock.time, clock.uptime);
            const uint64_t started = clock.uptime;
            const auto polled = logger.status().last;
            const int failures = logger.status().failures;
            clock.pass_ms(worker.step());
            if (logger.status().last != polled || logger.status().failures != failures) polls_ms.push_back(started);
        }
    }

    /// Whole seconds between the polls so far.
    std::vector<int> pauses() const {
        std::vector<int> list;
        for (size_t i = 1; i < polls_ms.size(); ++i) {
            list.push_back(static_cast<int>((polls_ms[i] - polls_ms[i - 1] + 500) / 1000));
        }
        return list;
    }

    FakeClock clock;
    FakeLock lock;
    FakePvs pvs{clock, lock};
    PvsClient client{pvs, clock};
    FakeStore store{lock};
    Readings readings;
    Logger logger{client, pvs, pvs, store, clock, readings, lock};
    LiveFeed live{lock};
    FakePge pge;
    PgeLogin login{"jo", "pass", ""};
    FakePgeStore pge_store;
    FakePgeRoom room{pge, clock, login};
    FakeHistory history;
    PgeSync sync{room, pge_store, history, los_angeles(), clock, lock};
    PvsWorker worker{logger, live, client, clock, nullptr};
    PvsWorker worker_with_pge{logger, live, client, clock, &sync};
    std::vector<uint64_t> polls_ms;
};

void test_poll_times() {
    EXPECT(next_poll(1'794'476'700) == 1'794'476'745);
    EXPECT(next_poll(1'794'476'745) == 1'794'477'045);
    EXPECT(seconds_to_next_poll(1'794'476'746, 0) == 299);
    EXPECT(seconds_to_next_poll(1'794'476'746, 1) == 60);
    EXPECT(seconds_to_next_poll(1'794'476'746, 2) == 120);
    EXPECT(seconds_to_next_poll(1'794'476'746, 9) == 299);
    EXPECT(seconds_to_next_poll(1'794'477'015, 1) == 30);
}

void test_polls_on_the_marks() {
    World world;
    world.clock.time += 100;
    world.run(3600);
    EXPECT(world.store.times.size() == 13);
    for (size_t i = 1; i < world.store.times.size(); ++i) {
        EXPECT(world.store.times[i] % kPollSeconds >= kPollOffsetSeconds);
        EXPECT(world.store.times[i] % kPollSeconds <= kPollOffsetSeconds + 1);
    }
    EXPECT(world.store.panel_count == 2 && world.store.site->source == Source::kLivedata);
    EXPECT(world.store.host.view() == kHost);
    EXPECT(world.pvs.requests.size() == 13 * 4);
    const PollStatus& status = world.logger.status();
    EXPECT(status.ok && status.failures == 0 && status.last == world.store.times.back());
    EXPECT(status.last_good == status.last && status.error.empty());
}

void test_one_poll_asks_for() {
    World world;
    EXPECT(world.logger.poll());
    EXPECT(world.pvs.paths() == std::vector<std::string>({kIdentityPath, kLoginPath, kLivePath, kPanelsPath}));
    for (const Request& request : world.pvs.requests) EXPECT(request.step_ms == PvsClient::kPollStepMs);

    World no_live;
    no_live.device().vars["/sys/livedata/pv_en"] = "nan";
    EXPECT(no_live.logger.poll());
    EXPECT(no_live.pvs.paths(2) == std::vector<std::string>({kLivePath, kMetersPath, kPanelsPath}));
    EXPECT(no_live.store.site->source == Source::kMeters);

    World nothing;
    for (auto item = nothing.device().vars.begin(); item != nothing.device().vars.end();) {
        item = item->first.rfind("/sys/info/", 0) == 0 ? std::next(item) : nothing.device().vars.erase(item);
    }
    EXPECT(!nothing.logger.poll());
    EXPECT(nothing.error() == "PVSNoData: the PVS returned no live data or meter readings");
}

void test_retries_and_search() {
    World world;
    world.run(1);
    const Device device = world.device();
    world.clock.pass(299);
    world.pvs.devices.clear();
    world.polls_ms.clear();
    world.run(170);
    EXPECT(world.pauses() == std::vector<int>({60}));
    EXPECT(world.logger.status().failures == 2 && !world.logger.status().ok);
    EXPECT(world.logger.status().last_good && world.pvs.scans == 0);

    world.pvs.devices[kNewHost] = device;
    world.run(20);
    EXPECT(world.pauses() == std::vector<int>({60, 120}));
    EXPECT(world.pvs.scans == 1 && world.logger.host().view() == kNewHost);
    EXPECT(world.store.host.view() == kHost);
    world.run(200);
    EXPECT(world.logger.status().ok && world.store.host.view() == kNewHost);
}

void test_searches_every_three_minutes_at_most() {
    World world;
    world.pvs.devices.clear();
    world.run(3600);
    EXPECT(world.pvs.scans == 11);
    EXPECT(world.logger.status().failures == 14);
    EXPECT(world.error() == "PVSUnreachable: could not talk to the PVS at 192.168.1.50");
}

void test_search_without_an_address() {
    World world("");
    EXPECT(world.logger.poll());
    EXPECT(world.pvs.scans == 1 && world.logger.host().view() == kHost);

    World lost("");
    lost.pvs.devices.clear();
    EXPECT(!lost.logger.poll() && !lost.logger.poll());
    EXPECT(lost.pvs.scans == 1 && lost.error() == "PVSError: no PVS found on this network");
}

void test_when_not_to_search() {
    World refused;
    refused.device().login_works = false;
    refused.run(3600);
    EXPECT(refused.pvs.scans == 0 && refused.logger.status().failures >= 12);

    World moved;
    const Device device = moved.device();
    moved.device().serial = "ZT000000000000T0002";
    moved.pvs.devices[kNewHost] = device;
    EXPECT(!moved.logger.poll());
    EXPECT(moved.pvs.scans == 1 && moved.logger.host().view() == kNewHost);
    EXPECT(moved.logger.poll());
}

void test_last_known_address_comes_first() {
    World world;
    world.store.host = Host(kNewHost);
    world.logger.begin(Host(kHost), Serial("T0001"));
    EXPECT(world.logger.host().view() == kNewHost);
}

void test_unset_clock() {
    World world;
    world.clock.set_ = false;
    world.clock.time = 100;
    world.device().clock_error = 1'794'476'645;
    EXPECT(world.logger.poll());
    EXPECT(world.clock.set_ && world.store.times.back() >= 1'794'476'745);

    World early;
    early.clock.set_ = false;
    early.clock.time = 100;
    early.device().clock_error = FakeClock::kBuilt - 1000;
    EXPECT(!early.logger.poll() && !early.clock.set_ && early.store.times.empty());
    EXPECT(early.error() == "PVSError: the time is not known yet");
    EXPECT(!early.logger.status().last);
}

void test_clock_without_internet() {
    const auto clock_after = [](int64_t since_internet, Time pvs_ahead) {
        World world;
        world.clock.uptime = 2 * kDaySeconds * uint64_t{1000};
        world.clock.internet_ms = world.clock.uptime - since_internet * 1000;
        world.device().clock_error = pvs_ahead;
        const Time before = world.clock.time;
        EXPECT(world.logger.poll());
        return world.clock.time - before;
    };
    EXPECT(clock_after(kDaySeconds - 10, 100) < 5);
    EXPECT(clock_after(kDaySeconds, 29) < 5);
    EXPECT(clock_after(kDaySeconds, 32) > 30);
    EXPECT(clock_after(kDaySeconds, -100) < -90);
}

void test_readings_from_the_future() {
    World world;
    const Time now = world.clock.time;
    world.store.times = {now - 300, now + 601 + 5, now + 90'000};
    world.device().clock_error = 45;
    EXPECT(!world.logger.poll());
    EXPECT(world.store.times.size() == 3);
    EXPECT(world.error().find("later than now") != std::string::npos);
    world.device().clock_error = -5;
    EXPECT(world.logger.poll());
    EXPECT(world.store.times.size() == 2 && world.store.times.back() - now < 5);

    World slightly;
    slightly.store.times = {now + 500};
    EXPECT(!slightly.logger.poll());
    EXPECT(slightly.store.times == std::vector<Time>({now + 500}));

    for (const std::optional<uint64_t> internet_ms : {std::optional<uint64_t>(), std::optional<uint64_t>(0)}) {
        World unsure;
        unsure.store.times = {now + 90'000};
        unsure.clock.uptime = kInternetTimeTrustMs;
        unsure.clock.internet_ms = internet_ms;
        EXPECT(!unsure.logger.poll() && unsure.store.times.size() == 1);
        EXPECT(unsure.error().find("later than now") != std::string::npos);
    }
}

/// 40 days of history, no internet, and a PVS whose clock is 30 days behind.
void test_a_wrong_pvs_clock_deletes_nothing() {
    for (const bool after_a_power_cut : {true, false}) {
        World world;
        const Time now = world.clock.time;
        SimFlash flash(48);
        HistoryStore history(flash, los_angeles());
        history.open();
        for (const Poll& poll : MadeHouse(2).polls(now - 40 * kDaySeconds, now - kPollSeconds, 1200)) {
            history.add(poll.time, poll.readings);
        }
        const Time newest = history.newest();
        Logger logger{world.client, world.pvs, world.pvs, history, world.clock, world.readings, world.lock};
        logger.begin(Host(kHost), Serial("T0001"));
        world.clock.internet_ms.reset();
        world.device().clock_error = -30 * kDaySeconds;
        if (after_a_power_cut) {
            world.clock.set_ = false;
            world.clock.time = 100;
            world.device().clock_error += now - 100;
        } else {
            world.clock.uptime = 2 * kInternetTimeTrustMs;
        }
        EXPECT(logger.poll() == !after_a_power_cut);
        EXPECT(world.clock.set_ == !after_a_power_cut);
        EXPECT(history.newest() >= newest && history.first_day() == los_angeles().day_start(now - 40 * kDaySeconds));
        EXPECT(history.energy(now - 2 * kDaySeconds, now).solar > kOne);
    }
}

void test_broken_flash() {
    World world;
    world.store.flash_broken = true;
    EXPECT(!world.logger.poll());
    EXPECT(world.error() == "OSError: the reading could not be written to the flash");
    EXPECT(world.pvs.scans == 0);
}

void test_live_readings() {
    World world;
    world.clock.time += 5;
    world.run(20);
    const size_t before = world.pvs.requests.size();
    EXPECT(before == 4);
    EXPECT(!world.live.read(world.clock.time, world.clock.uptime));
    world.run(60, true);
    uint64_t last = 0;
    int count = 0;
    for (size_t i = before; i < world.pvs.requests.size(); ++i) {
        const Request& request = world.pvs.requests[i];
        EXPECT(request.path == kLivePath && request.step_ms == PvsClient::kLiveStepMs);
        EXPECT(last == 0 || request.at_ms - last >= LiveFeed::kHoldMs);
        last = request.at_ms;
        ++count;
    }
    EXPECT(count >= 11 && count <= 15);
    const std::optional<LiveReading> reading = world.live.read(world.clock.time, world.clock.uptime);
    EXPECT(reading && world.clock.time - reading->time <= 6);
    EXPECT(reading->solar_kw == 2'971'486 && reading->grid_kw == -1'447'360 && reading->home_kw == 1'524'126);

    const size_t closed = world.pvs.requests.size();
    world.run(60);
    EXPECT(world.pvs.requests.size() <= closed + 4);
    EXPECT(!world.live.read(world.clock.time + 60, world.clock.uptime));
}

void test_live_after_a_failure() {
    World world;
    world.run(5);
    world.pvs.devices.clear();
    const size_t before = world.pvs.requests.size();
    world.run(61, true);
    EXPECT(world.pvs.requests.size() == before + 3);
    EXPECT(!world.live.read(world.clock.time, world.clock.uptime));

    World stale;
    stale.run(5);
    stale.device().clock_error = -70;
    stale.run(10, true);
    EXPECT(!stale.live.read(stale.clock.time, stale.clock.uptime));
}

/// The daily pull follows a poll, and a wish from the dashboard doesn't wait for one.
void test_the_check_against_pge() {
    World world;
    world.clock.time = minutes_into({2026, 11, 12}, 7 * 60) + 10;
    world.device().login_works = false;
    world.worker_with_pge.step();
    EXPECT(!world.pvs.requests.empty() && world.sync.status().last_sync > 0);
    const size_t asked = world.pge.asked.size();
    world.worker_with_pge.step();
    EXPECT(world.pge.asked.size() == asked);
    world.sync.pull();
    world.worker_with_pge.step();
    EXPECT(world.pge.asked.size() == 2 * asked && world.logger.status().failures == 1);
}

void test_stuck() {
    World world;
    EXPECT(!world.worker.stuck(world.clock.uptime));
    EXPECT(world.worker.stuck((kStuckSeconds + 1) * 1000));
    world.run(3600);
    EXPECT(!world.worker.stuck(world.clock.uptime));
    EXPECT(!world.worker.stuck(world.polls_ms.back() + kStuckSeconds * 1000));
    EXPECT(world.worker.stuck(world.polls_ms.back() + (kStuckSeconds + 1) * 1000));
}

}

int main() {
    test_poll_times();
    test_polls_on_the_marks();
    test_one_poll_asks_for();
    test_retries_and_search();
    test_searches_every_three_minutes_at_most();
    test_search_without_an_address();
    test_when_not_to_search();
    test_last_known_address_comes_first();
    test_unset_clock();
    test_clock_without_internet();
    test_readings_from_the_future();
    test_a_wrong_pvs_clock_deletes_nothing();
    test_broken_flash();
    test_live_readings();
    test_live_after_a_failure();
    test_the_check_against_pge();
    test_stuck();
}
