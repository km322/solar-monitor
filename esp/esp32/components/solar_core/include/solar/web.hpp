#pragma once

#include <string_view>
#include <variant>

#include "solar/api.hpp"
#include "solar/card_copy.hpp"
#include "solar/http.hpp"
#include "solar/pge_sync.hpp"
#include "solar/roof.hpp"
#include "solar/sign_in.hpp"
#include "solar/timelapse.hpp"
#include "solar/update.hpp"

namespace solar {

struct DashboardSettings {
    Text<64> site_name;
    const TimeZone* zone = nullptr;
    std::string_view version;
    /// "http://solar-monitor.local"
    std::string_view home_url;
    /// Null without an SD card reader.
    const CardCopy* card = nullptr;
    /// Null without a pge.com login.
    PgeSync* pge = nullptr;
};

/// Answers every request, on the web server's one task.
class Dashboard {
   public:
    Dashboard(const HistoryReader& history, const Logger& logger, LiveFeed& live, const Clock& clock, Lock& lock,
              const Sessions& sessions, const DashboardSettings& settings, RoofStore& roof, Updater& updater)
        : history_(history),
          logger_(logger),
          live_(live),
          clock_(clock),
          lock_(lock),
          sessions_(sessions),
          settings_(settings),
          roof_(roof),
          updater_(updater) {}

    /// Except with kDone, nothing has been sent yet, and the PVS task must answer: with run_check(), or with the updater's
    /// status after its check().
    enum class Next : uint8_t { kDone, kRunCheck, kFindUpdate };
    Next answer(const Request& request, Response& response);

   private:
    void answer_get(const Request& request, std::string_view path, Response& response);
    Next answer_post(const Request& request, std::string_view path, Response& response);
    void answer_api(const Request& request, std::string_view path, Response& response);
    void install_update(const Request& request, Response& response);
    void send_update(Response& response) const;
    void sign_in(const Request& request, Response& response);
    void save_roof(const Request& request, Response& response);
    void step_pge(const Request& request, std::string_view path, Response& response);
    void send_signin_page(Response& response, int status, std::string_view error, std::string_view username,
                          bool remember) const;
    void send_csv(Response& response, std::string_view name) const;
    void send_timelapse(const Request& request, Response& response);
    void send_misdirected(Response& response, std::string_view path) const;
    bool signed_in(const Request& request) const;
    /// Needs the lock while it is used.
    ApiContext context(std::string_view roof) const;

    const HistoryReader& history_;
    const Logger& logger_;
    LiveFeed& live_;
    const Clock& clock_;
    Lock& lock_;
    const Sessions& sessions_;
    const DashboardSettings& settings_;
    RoofStore& roof_;
    Updater& updater_;
    Throttle throttle_;
    struct Replay {
        Timelapse::Panel panels[kMaxPanels];
    };
    /// What the answer that is being written needs.
    std::variant<Replay, PgeHours> scratch_;
};

}
