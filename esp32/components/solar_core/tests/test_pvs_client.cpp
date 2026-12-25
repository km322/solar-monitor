#include "expect.hpp"
#include "fake_pvs.hpp"
#include "solar/pvs_client.hpp"

using namespace solar;

namespace {

const std::string kHost = "192.168.1.50";
const std::vector<std::string> kSignIn = {kIdentityPath, kLoginPath};

struct World {
    World() {
        pvs.devices[kHost] = fixture_device();
        client.use(Host(kHost), Serial("t0001"));
    }

    Device& device() { return pvs.devices[kHost]; }

    PvsResult read(const char* path) {
        collected.vars.clear();
        retries = 0;
        return client.read(path, collected, [](void* world) { static_cast<World*>(world)->start_over(); }, this);
    }
    void start_over() {
        ++retries;
        collected.vars.clear();
    }

    /// The paths asked for by one read().
    std::vector<std::string> read_paths(const char* path, PvsResult expected = PvsResult::kOk) {
        const size_t before = pvs.requests.size();
        EXPECT(read(path) == expected);
        return pvs.paths(before);
    }

    FakeClock clock;
    FakeLock lock;
    FakePvs pvs{clock, lock};
    PvsClient client{pvs, clock};
    VarsMap collected;
    int retries = 0;
};

std::vector<std::string> operator+(std::vector<std::string> a, const std::vector<std::string>& b) {
    a.insert(a.end(), b.begin(), b.end());
    return a;
}

void test_session_is_used_until_it_is_old() {
    World world;
    EXPECT(world.read_paths(kLivePath) == kSignIn + std::vector<std::string>{kLivePath});
    EXPECT(world.client.found() == 12 && world.collected.vars.size() == 12);
    EXPECT(world.read_paths(kPanelsPath) == std::vector<std::string>{kPanelsPath});
    world.clock.pass(230);
    EXPECT(world.read_paths(kLivePath) == std::vector<std::string>{kLivePath});
    world.clock.pass(11);
    EXPECT(world.read_paths(kLivePath) == kSignIn + std::vector<std::string>{kLivePath});
}

void test_session_from_the_body() {
    World world;
    world.device().cookie_in_body = true;
    EXPECT(world.read(kLivePath) == PvsResult::kOk && world.client.found() == 12);
}

void test_signs_in_again_when_the_session_ended() {
    const std::vector<std::string> twice =
        std::vector<std::string>{kLivePath} + kSignIn + std::vector<std::string>{kLivePath};
    for (const int status : {401, 403, 500, 1}) {
        World world;
        EXPECT(world.read(kPanelsPath) == PvsResult::kOk);
        world.device().next_statuses = {status};
        EXPECT(world.read_paths(kLivePath) == twice);
        EXPECT(world.retries == 1 && world.collected.vars.size() == 12);
        world.device().next_statuses = {status, status};
        EXPECT(world.read_paths(kLivePath, PvsResult::kHttpError) == twice);
    }
    World world;
    world.device().next_statuses = {404};
    EXPECT(world.read(kLivePath) == PvsResult::kHttpError);
    EXPECT(std::string(world.client.error()) == "PVSHTTPError: PVS returned HTTP 404");
    EXPECT(world.pvs.logins() == 1);
}

void test_nothing_matching() {
    World world;
    world.device().vars.erase("/sys/info/uptime");
    EXPECT(world.read_paths(kUptimePath) == kSignIn + std::vector<std::string>{kUptimePath});
    EXPECT(world.client.found() == 0);
    EXPECT(world.read_paths(kUptimePath).size() == 4);
    EXPECT(world.read(kLivePath) == PvsResult::kOk);
    EXPECT(world.read_paths(kUptimePath).size() == 1);
    world.clock.pass(31);
    EXPECT(world.read_paths(kUptimePath).size() == 4);
}

void test_no_password_for_another_device() {
    World world;
    EXPECT(world.read(kLivePath) == PvsResult::kOk);
    world.device().serial = "ZT000000000000T0002";
    world.clock.pass(300);
    EXPECT(world.read_paths(kLivePath, PvsResult::kWrongDevice) == std::vector<std::string>{kIdentityPath});
    EXPECT(std::string(world.client.error()) ==
           "PVSIdentityError: the device at 192.168.1.50 is not the configured PVS; not sending the password");

    World taken_over;
    EXPECT(taken_over.read(kLivePath) == PvsResult::kOk);
    taken_over.device().serial = "";
    ++taken_over.device().session;
    EXPECT(taken_over.read(kLivePath) == PvsResult::kWrongDevice);
    EXPECT(taken_over.pvs.logins() == 1);
}

void test_failures() {
    World world;
    world.device().login_works = false;
    EXPECT(world.read(kLivePath) == PvsResult::kLoginRefused);
    EXPECT(std::string(world.client.error()) == "PVSAuthError: the PVS rejected the login (check the serial number)");
    world.device().always_status = 403;
    Identity identity;
    EXPECT(world.client.read_identity(identity) == PvsResult::kHttpError && world.client.status() == 403);
    world.pvs.devices.clear();
    EXPECT(world.client.read_identity(identity) == PvsResult::kUnreachable);
    world.client.use(Host(), Serial("T0001"));
    const size_t before = world.pvs.requests.size();
    EXPECT(world.read(kLivePath) == PvsResult::kUnreachable);
    world.client.use(Host(kHost), Serial("0001"));
    EXPECT(world.read(kLivePath) == PvsResult::kLoginRefused);
    EXPECT(world.pvs.requests.size() == before);
}

void test_search_asks_for_serials_only() {
    World world;
    Device other = fixture_device();
    other.serial = "ZT000000000000T0002";
    Device printer;
    printer.serial = "ZT000000000000T0001";
    printer.vars["/sys/info/model"] = "Printer";
    Device broken;
    broken.always_status = 404;
    world.pvs.devices = {{"192.168.1.2", printer}, {"192.168.1.3", other}, {"192.168.1.4", broken}};
    Host found, another;
    EXPECT(!find_pvs(world.pvs, world.clock, world.pvs, Serial("T0001"), found, another));
    EXPECT(found.empty() && another.view() == "192.168.1.3");
    world.pvs.devices[kHost] = fixture_device();
    EXPECT(find_pvs(world.pvs, world.clock, world.pvs, Serial("T0001"), found, another));
    EXPECT(found.view() == kHost);
    for (const Request& request : world.pvs.requests) {
        EXPECT(request.path == kIdentityPath && request.header.empty() && request.step_ms == PvsClient::kLiveStepMs);
    }
}

}

int main() {
    test_session_is_used_until_it_is_old();
    test_session_from_the_body();
    test_signs_in_again_when_the_session_ended();
    test_nothing_matching();
    test_no_password_for_another_device();
    test_failures();
    test_search_asks_for_serials_only();
}
