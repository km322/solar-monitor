#pragma once

#include <string_view>

#include "solar/card.hpp"
#include "solar/display.hpp"
#include "solar/http.hpp"
#include "solar/types.hpp"

namespace solar {

struct Settings {
    Text<33> wifi_name;
    Text<65> wifi_password;
    /// Full, or at least the last 5 characters.
    Serial serial;
    /// Empty: search for it.
    Host pvs_address;
    Text<64> site_name;
    /// A TimeZone name.
    Text<40> zone;
    /// For the dashboard; empty: no sign-in.
    Text<64> username;
    Text<64> password;
    /// For parse_card_pins(); empty: no SD card reader.
    Text<24> card_pins;
    /// The name of a Display; empty: none.
    Text<16> display;
    /// For parse_display_pins(), when the display is not part of a board.
    Text<32> display_pins;
    /// How to correct its colors: empty, "swap", "invert" or "both".
    Text<8> display_colors;
    /// For pge.com; empty: no check against PG&E.
    Text<64> pge_username;
    Text<64> pge_password;
    /// Of an electric account there, or its last digits. Empty: the first one.
    Text<24> pge_account;

    /// Enough to start: a Wi-Fi name, a serial and a known zone.
    bool complete() const;
    bool has_same_pge_login(const Settings& other) const;
};

ChosenDisplay chosen_display(const Settings& settings);

/// Reads the submitted form over `settings`. A blank password stays as it was, unless the name it belongs to changed.
/// Null, or a message about the first thing wrong; `settings` is then only good for showing what was typed.
const char* read_setup_form(std::string_view form, Settings& settings);

/// The Wi-Fi names in range.
struct Networks {
    const Text<33>* names = nullptr;
    int count = 0;
};

/// The web server while the board has its own network, the only place where settings can be changed. It runs instead
/// of the dashboard, never beside it.
class SetupSite {
   public:
    /// `address` is the board's own, "http://192.168.4.1". `usual_pins` are an example for an SD card reader. The two
    /// `usable` say whether this chip can use such pins. `save` is false if it could not.
    SetupSite(const Settings& settings, Networks networks, std::string_view address, std::string_view home_url,
              std::string_view usual_pins, Chip chip, bool (*card_usable)(const CardPins& pins),
              bool (*display_usable)(const DisplayPins& pins), bool (*save)(const Settings& settings))
        : settings_(settings),
          networks_(networks),
          address_(address),
          home_url_(home_url),
          usual_pins_(usual_pins),
          chip_(chip),
          card_usable_(card_usable),
          display_usable_(display_usable),
          save_(save) {}

    /// Sends any other address on to the page, so that phones open it by themselves. True once new settings are saved.
    bool answer(const Request& request, Response& response);

   private:
    /// A message, or null.
    const char* pins_error(const Settings& typed) const;
    void send_page(Response& response, const Settings& typed, const char* error) const;
    void send_done_page(Response& response) const;

    const Settings& settings_;
    Networks networks_;
    std::string_view address_;
    std::string_view home_url_;
    std::string_view usual_pins_;
    Chip chip_;
    bool (*card_usable_)(const CardPins& pins);
    bool (*display_usable_)(const DisplayPins& pins);
    bool (*save_)(const Settings& settings);
};

}
