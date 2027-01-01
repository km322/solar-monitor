#include "solar/logger.hpp"

#include <algorithm>
#include <cstdlib>
#include <iterator>

#include "solar/pge_sync.hpp"

namespace solar {
namespace {

class LiveSink final : public VarSink {
   public:
    explicit LiveSink(LiveValues& live) : live_(live) {}
    void on_var(std::string_view name, std::string_view value) override { file_live(live_, name, value); }

   private:
    LiveValues& live_;
};

}

Time next_poll(Time now) {
    const Time since_mark = ((now - kPollOffsetSeconds) % kPollSeconds + kPollSeconds) % kPollSeconds;
    return now - since_mark + kPollSeconds;
}

int seconds_to_next_poll(Time now, int failures) {
    const int aligned = static_cast<int>(next_poll(now) - now);
    if (failures == 0) return aligned;
    return std::min(aligned, kRetrySeconds[std::min<int>(failures, std::size(kRetrySeconds)) - 1]);
}

Logger::Logger(PvsClient& client, Transport& transport, Scanner& scanner, ReadingStore& store, Clock& clock,
               Readings& readings, Lock& lock)
    : client_(client),
      transport_(transport),
      scanner_(scanner),
      store_(store),
      clock_(clock),
      readings_(readings),
      lock_(lock) {}

void Logger::begin(const Host& configured, const Serial& serial) {
    host_ = store_.pvs_host().empty() ? configured : store_.pvs_host();
    serial_ = serial;
    client_.use(host_, serial_);
}

bool Logger::poll() {
    if (status_.failures == 0) failing_since_ms_ = clock_.uptime_ms();
    if (host_.empty() && search_due(true)) search();
    if (host_.empty()) return fail("PVSError: no PVS found on this network");

    const PvsResult result = read_pvs();
    if (result != PvsResult::kOk) {
        fail(result == PvsResult::kNothingFound ? "PVSNoData: the PVS returned no live data or meter readings"
                                                : client_.error());
        if (result != PvsResult::kLoginRefused && search_due(result == PvsResult::kWrongDevice)) search();
        return false;
    }
    if (!clock_.is_set()) return fail("PVSError: the time is not known yet");
    const Time now = clock_.now();
    if (const char* error = store_reading(now)) return fail(error);

    const Guard guard(lock_);
    status_ = {};
    status_.ok = true;
    status_.last = status_.last_good = now;
    return true;
}

PvsResult Logger::read_pvs() {
    Identity identity;
    ReadingsCollector collector(readings_, identity);
    readings_.clear();
    client_.set_step_ms(PvsClient::kPollStepMs);
    client_.forget_session();
    PvsResult result =
        client_.read(kLivePath, collector, [](void* live) { *static_cast<LiveValues*>(live) = {}; }, &readings_.live);
    if (result != PvsResult::kOk) return result;
    follow_pvs_clock();
    if (!livedata_usable(readings_.live, clock_.now())) {
        result = client_.read(
            kMetersPath, collector, [](void* meters) { static_cast<Meters*>(meters)->count = 0; }, &readings_.meters);
        if (result != PvsResult::kOk) return result;
    }
    result = client_.read(
        kPanelsPath, collector, [](void* readings) { static_cast<Readings*>(readings)->panel_count = 0; }, &readings_);
    if (result != PvsResult::kOk) return result;
    readings_.sort_panels();
    return readings_.live.found > 0 || readings_.meters.count > 0 ? PvsResult::kOk : PvsResult::kNothingFound;
}

void Logger::follow_pvs_clock() {
    const std::optional<Time> pvs = readings_.live.time;
    if (!pvs || *pvs < clock_.built() || store_.newest() > *pvs + kFutureSeconds) return;
    const bool wrong = clock_.internet_age_ms().value_or(clock_.uptime_ms()) >= kInternetTimeTrustMs &&
                       std::llabs(clock_.now() - *pvs) > kClockToleranceSeconds;
    if (!clock_.is_set() || wrong) clock_.set(*pvs);
}

const char* Logger::store_reading(Time now) {
    const std::optional<Time> pvs = readings_.live.time;
    const Guard guard(lock_);
    if (store_.newest() > now + kFutureSeconds) {
        const bool from_internet = clock_.internet_age_ms().value_or(kInternetTimeTrustMs) < kInternetTimeTrustMs;
        if (!from_internet || !pvs || std::llabs(now - *pvs) > kClockToleranceSeconds) {
            return "PVSError: stored readings are later than now, and internet time and the PVS do not both confirm "
                   "the clock";
        }
        store_.drop_after(now);
    }
    switch (store_.add(now, readings_)) {
        case ReadingStore::Added::kTooOld: return "PVSError: the newest stored reading is not older than this one";
        case ReadingStore::Added::kFlashError: return "OSError: the reading could not be written to the flash";
        case ReadingStore::Added::kStored: break;
    }
    store_.remember_pvs_host(host_);
    return nullptr;
}

bool Logger::fail(const char* error) {
    client_.forget_session();
    const Guard guard(lock_);
    status_.ok = false;
    if (clock_.is_set()) status_.last = clock_.now();
    ++status_.failures;
    status_.error.assign(error);
    return false;
}

bool Logger::search_due(bool at_once) const {
    const uint64_t now = clock_.uptime_ms();
    if (searched_ms_ && now - *searched_ms_ < kSearchEverySeconds * 1000) return false;
    return at_once || now - failing_since_ms_ >= kSearchAfterSeconds * 1000;
}

void Logger::search() {
    searched_ms_ = clock_.uptime_ms();
    Host found, other;
    if (!find_pvs(transport_, clock_, scanner_, serial_, found, other) || found == host_) return;
    client_.use(found, serial_);
    const Guard guard(lock_);
    host_ = found;
}

std::optional<LiveReading> LiveFeed::read(Time now, uint64_t uptime_ms) {
    wanted_until_ms_ = uptime_ms + kWantedMs;
    if (!reading_ || std::llabs(now - reading_->time) > kMaxAgeSeconds) return std::nullopt;
    return reading_;
}

bool LiveFeed::due(uint64_t uptime_ms) const {
    const Guard guard(lock_);
    return uptime_ms < wanted_until_ms_ && uptime_ms >= next_ms_;
}

void LiveFeed::refresh(PvsClient& client, const Clock& clock) {
    LiveValues live;
    LiveSink sink(live);
    client.set_step_ms(PvsClient::kLiveStepMs);
    const PvsResult result =
        client.read(kLivePath, sink, [](void* values) { *static_cast<LiveValues*>(values) = {}; }, &live);
    if (result != PvsResult::kOk) client.forget_session();

    const Guard guard(lock_);
    reading_.reset();
    if (result == PvsResult::kOk && live.time) {
        reading_ = LiveReading{*live.time, live.solar_kw, live.grid_kw, live.home_kw};
    }
    next_ms_ = clock.uptime_ms() + (result == PvsResult::kOk ? kHoldMs : kRetryMs);
}

uint32_t PvsWorker::step() {
    const uint64_t now = clock_.uptime_ms();
    const bool is_poll = now >= next_poll_ms_;
    if (is_poll) {
        last_start_s_ = static_cast<uint32_t>(now / 1000);
        logger_.poll();
        next_poll_ms_ = clock_.uptime_ms() + seconds_to_next_poll(clock_.now(), logger_.status().failures) * 1000;
    } else if (live_.due(now)) {
        live_.refresh(client_, clock_);
    }
    if (pge_) pge_->work(is_poll);
    const uint64_t after = clock_.uptime_ms();
    return after >= next_poll_ms_ ? 0 : static_cast<uint32_t>(std::min<uint64_t>(next_poll_ms_ - after, kIdleMs));
}

bool PvsWorker::stuck(uint64_t uptime_ms) const { return uptime_ms / 1000 > last_start_s_ + uint64_t{kStuckSeconds}; }

}
