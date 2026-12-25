#pragma once

#include <string_view>

#include "solar/card.hpp"
#include "solar/http.hpp"
#include "solar/types.hpp"

namespace solar {

struct Settings {
    Text<33> wifi_name;
    Text<65> wifi_password;
    /// Full, or at least the last 5 characters.
    Serial serial;
    /// Or empty: search for it.
    Host pvs_address;
    Text<64> site_name;
    /// A TimeZone name.
    Text<40> zone;
    /// Of the dashboard; empty: no sign-in.
    Text<64> username;
    Text<64> password;
    /// Those of an SD card reader, see parse_card_pins(); empty: none.
    Text<24> card_pins;

    /// Enough to start: a Wi-Fi name, a serial and a known zone.
    bool complete() const;
};

/// Reads the submitted form over `settings`. Passwords left blank stay as they were, unless the Wi-Fi name or
/// the username they belong to changed. Returns null, or a message for the page about the first thing wrong;
/// `settings` then has what was typed, to be shown again but not to be kept.
const char* read_setup_form(std::string_view form, Settings& settings);

/// The Wi-Fi names in range.
struct Networks {
    const Text<33>* names = nullptr;
    int count = 0;
};

/// The web server while the board has its own network, the only place where settings can be changed. It answers
/// nothing of the dashboard: the firmware starts one or the other, never both.
class SetupSite {
   public:
    /// `address` is the board's own, "http://192.168.4.1". `usual_pins` are an example for an SD card reader, and
    /// `usable` says whether this chip can use others. `save` keeps good settings; false if it could not.
    SetupSite(const Settings& settings, Networks networks, std::string_view address, std::string_view home_url,
              std::string_view usual_pins, bool (*usable)(const CardPins& pins), bool (*save)(const Settings& settings))
        : settings_(settings),
          networks_(networks),
          address_(address),
          home_url_(home_url),
          usual_pins_(usual_pins),
          usable_(usable),
          save_(save) {}

    /// GET / is the page and POST / takes the form, from this page only. Any other address is sent on to the
    /// page, so phones open it by themselves. True once good settings are saved: the firmware then restarts.
    bool answer(const Request& request, Response& response);

   private:
    /// A message, or null when the pins are right or there are none.
    const char* pins_error(const Settings& typed) const;
    void send_page(Response& response, const Settings& typed, const char* error) const;
    void send_done_page(Response& response) const;

    const Settings& settings_;
    Networks networks_;
    std::string_view address_;
    std::string_view home_url_;
    std::string_view usual_pins_;
    bool (*usable_)(const CardPins& pins);
    bool (*save_)(const Settings& settings);
};

}
