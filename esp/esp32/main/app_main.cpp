#include <new>

#include "card_task.hpp"
#include "clock.hpp"
#include "display.hpp"
#include "esp_log.h"
#include "history_flash.hpp"
#include "https.hpp"
#include "net.hpp"
#include "nvs_flash.h"
#include "pge.hpp"
#include "pvs_link.hpp"
#include "pvs_task.hpp"
#include "scanner.hpp"
#include "sd_card.hpp"
#include "sdkconfig.h"
#include "settings.hpp"
#include "setup_mode.hpp"
#include "slots.hpp"
#include "solar/history_store.hpp"
#include "task_lock.hpp"
#include "watch.hpp"
#include "web.hpp"
#if CONFIG_SM_PROBE
#include "probe.hpp"
#endif

namespace {

constexpr char kTag[] = "main";
constexpr uint32_t kOfflineSeconds = 30 * 60;

/// Null when no card reader is set up. On the heap, so that only boards with one give up the memory.
solar::CardCopy* make_card_copy(const solar::Settings& settings, const solar::HistoryStore& history,
                                const solar::PollStatus& polls, const solar::Clock& clock,
                                const solar::TimeZone& zone, solar::Lock& lock) {
    const std::optional<solar::CardPins> pins = solar::parse_card_pins(settings.card_pins.view());
    if (!pins || !SdCard::usable(*pins)) return nullptr;
    static SdCard card(*pins);
    return new (std::nothrow) solar::CardCopy(card, history, polls, clock, zone, lock, web::version());
}

void start_dashboard(const solar::Settings& settings) {
    const solar::TimeZone& zone = *solar::TimeZone::find(settings.zone.view());
    static HistoryFlash flash;
    static solar::HistoryStore history(flash, zone);
    flash.open();
    history.open();
    history.set_configured_host(settings.pvs_address);

    net::start_station(settings.wifi_name.c_str(), settings.wifi_password.c_str());
    watch::require("no home network", [] { return net::wait_until_online(0); }, kOfflineSeconds);
    static BoardClock clock;
    clock.start_internet_time();

    static TaskLock lock;
    static pvs::Link link;
    static HomeScanner scanner;
    static solar::Readings readings;
    static solar::PvsClient client(link, clock);
    static solar::Logger logger(client, link, scanner, history, clock, readings, lock);
    static solar::LiveFeed live(lock);
    solar::PgeSync* const pge_sync = pge::make_sync(settings, history, zone, clock, lock);
    static solar::PvsWorker worker(logger, live, client, clock, pge_sync);
    solar::CardCopy* const card = make_card_copy(settings, history, logger.status(), clock, zone, lock);
    static const solar::CheckTools check_tools{
        client,   link,     scanner,  clock,    logger, history, lock, zone,
        readings, settings.pvs_address, settings.serial, card ? &card->status() : nullptr};
    logger.begin(settings.pvs_address, settings.serial);

    solar::Digest secret;
    settings::load_secret(secret);
    static solar::Sessions sessions;
    sessions.begin(settings.username.view(), settings.password.view(), secret);
    static const solar::DashboardSettings dashboard_settings{settings.site_name, &zone, web::version(),
                                                             net::kHomeUrl,      card,  pge_sync};
    static settings::RoofFlash roof(web::body_buffer);
    static https::Internet internet;
    static FirmwareSlots slots;
    static solar::Updater updater(internet, slots, clock, lock, {web::version(), CONFIG_IDF_TARGET, CONFIG_SM_GITHUB});
    static solar::Dashboard dashboard(history, logger, live, clock, lock, sessions, dashboard_settings, roof, updater);
    pvs_task::start(worker, check_tools, updater, pge_sync);
    web::start_dashboard(dashboard, pvs_task::check);
    if (card) card_task::start(*card);
    display::start(solar::chosen_display(settings), {history, logger, clock, zone, lock});
}

}

extern "C" void app_main() {
    ESP_LOGI(kTag, "Solar Monitor %s", web::version());
    watch::start();
    watch_new_version();
    ESP_ERROR_CHECK_WITHOUT_ABORT(nvs_flash_init());
    static const solar::Settings settings = settings::load();
    setup_mode::watch_button();
    if (setup_mode::wanted() || !settings.complete()) {
        setup_mode::start(settings);
    } else {
        start_dashboard(settings);
    }
#if CONFIG_SM_PROBE
    probe::start();
#endif
}
