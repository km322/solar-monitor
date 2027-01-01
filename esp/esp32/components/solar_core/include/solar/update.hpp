#pragma once

#include "solar/json.hpp"
#include "solar/pvs_client.hpp"

namespace solar {

/// Room for the addresses that GitHub redirects to. They have about 1,000 characters.
using Url = Text<2048>;

struct Firmware {
    std::string_view version;
    /// As in the names of a release's files, "esp32c3".
    std::string_view chip;
    /// Where its releases are, "https://github.com/owner/repository".
    std::string_view home;
};

/// The two places for the firmware: one runs, the other one takes the update.
class Slots {
   public:
    virtual bool begin() = 0;
    /// The partition table in use. Needs a begin() that worked.
    virtual std::string_view table() const = 0;
    virtual bool write(std::string_view piece) = 0;
    /// Checks the whole program, and has the next start try it.
    virtual bool finish() = 0;
    /// Forgets an update that was not finished, if there is one.
    virtual void abort() = 0;
    /// Gives a browser time to see that the update got this far.
    virtual void restart() = 0;

    /// The version in the other place when the board started, or "".
    virtual std::string_view other_version() const = 0;
    /// Whether that one was tried, and did not prove itself.
    virtual bool other_failed() const = 0;
    /// Whether the version that runs has yet to prove itself.
    virtual bool on_trial() const = 0;

   protected:
    ~Slots() = default;
};

/// The Update button: finds the newest release and installs it. Nothing asks GitHub by itself.
class Updater {
   public:
    static constexpr uint32_t kCheckMs = 60'000;
    static constexpr uint32_t kDownloadMs = 600'000;
    static constexpr int kMaxRedirects = 5;

    Updater(Internet& internet, Slots& slots, const Clock& clock, Lock& lock, const Firmware& firmware)
        : internet_(internet), slots_(slots), clock_(clock), lock_(lock), firmware_(firmware) {}

    /// Says yes to the newest release, or joins the update that is running. False if `version` is another one.
    bool accept(std::string_view version);
    bool is_running() const;
    /// The same as the Python app's /api/update.
    void write_status(Json& json) const;

    /// For the PVS task: this asks GitHub for the newest release, and run() installs the accepted one, if there is one.
    void check();
    void run();

   private:
    enum class Step : uint8_t { kNone, kDownload, kTest, kRestart };
    struct State {
        Text<16> latest;
        Step step = Step::kNone;
        /// Why the last check or update stopped, or null.
        const char* problem = nullptr;
        bool by_hand = false;
    };

    State state() const;
    bool is_newer(std::string_view version) const;
    /// Asks for `url_` and follows redirects, which leave the last address there. Without a `body` it only looks.
    WebReply get(uint32_t total_ms, BodySink* body);
    void enter(Step step);
    void stop(const char* problem, bool by_hand = false);

    Internet& internet_;
    Slots& slots_;
    const Clock& clock_;
    /// Guards `state_`.
    Lock& lock_;
    const Firmware firmware_;
    State state_;
    Url url_;
};

/// Whether a new version works well enough to stay, `uptime_ms` after a start. `works`: the board is on the home network
/// and its web server answers. kFailed brings back the version before it, with a restart.
enum class Proof : uint8_t { kWait, kPassed, kFailed };
Proof judge(uint64_t uptime_ms, bool works);

}
