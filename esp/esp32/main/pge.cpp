#include "pge.hpp"

#include <memory>
#include <new>

#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "https.hpp"
#include "settings.hpp"
#include "watch.hpp"

namespace pge {
namespace {

/// A connection takes up to 28 KB for a moment, 17 of them in one block. The rest is for the web server and the Wi-Fi.
constexpr size_t kFreeBytes = 48 * 1024;
constexpr size_t kBlockBytes = 28 * 1024;
constexpr int kWaitSeconds = 30;

bool has_room(size_t client_bytes) {
    const watch::Memory memory = watch::memory();
    return memory.free >= kFreeBytes + client_bytes && memory.largest_block >= kBlockBytes;
}

/// Waits while browsers that load the dashboard need the memory.
class PatientInternet final : public solar::Internet {
   public:
    solar::WebReply ask(const solar::WebRequest& request, solar::WebSink& sink) override {
        for (int i = 0; !has_room(0); ++i) {
            if (i == kWaitSeconds) return {solar::Outcome::kStopped};
            vTaskDelay(pdMS_TO_TICKS(1000));
        }
        return internet_.ask(request, sink);
    }

   private:
    https::Internet internet_;
};

class Room final : public solar::PgeRoom {
   public:
    Room(const solar::Clock& clock, const solar::PgeLogin& login) : clock_(clock), login_(login) {}

    solar::PgeClient* open() override {
        if (!has_room(sizeof(solar::PgeClient))) return nullptr;
        client_.reset(new (std::nothrow) solar::PgeClient(internet_, clock_, login_));
        return client_.get();
    }
    void close() override { client_.reset(); }

   private:
    PatientInternet internet_;
    const solar::Clock& clock_;
    const solar::PgeLogin& login_;
    std::unique_ptr<solar::PgeClient> client_;
};

struct Check {
    Check(const solar::Settings& settings, const solar::HistoryReader& history, const solar::TimeZone& zone,
          const solar::Clock& clock, solar::Lock& lock)
        : login{settings.pge_username.view(), settings.pge_password.view(), settings.pge_account.view()},
          room(clock, login),
          sync(room, flash, history, zone, clock, lock) {}

    const solar::PgeLogin login;
    Room room;
    settings::PgeFlash flash;
    solar::PgeSync sync;
};

}

solar::PgeSync* make_sync(const solar::Settings& settings, const solar::HistoryReader& history,
                          const solar::TimeZone& zone, const solar::Clock& clock, solar::Lock& lock) {
    if (settings.pge_username.empty()) return nullptr;
    Check* const check = new (std::nothrow) Check(settings, history, zone, clock, lock);
    return check ? &check->sync : nullptr;
}

}
