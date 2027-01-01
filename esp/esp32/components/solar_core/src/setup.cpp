#include "solar/setup.hpp"

#include <algorithm>

#include "solar/pvs.hpp"
#include "solar/timezone.hpp"
#include "text.hpp"

namespace solar {
namespace {

constexpr std::string_view kDefaultSiteName = "Our Solar";
constexpr size_t kMinWifiPassword = 8;

/// For displays that are sold under the same name, but differ in this.
struct ColorFix {
    /// As it is saved.
    const char* name;
    const char* label;
    bool inverted, swapped;
};
constexpr ColorFix kColorFixes[] = {{"", "As they are", false, false},
                                    {"swap", "Swap red and blue", false, true},
                                    {"invert", "Invert them, if it looks like a photo negative", true, false},
                                    {"both", "Do both", true, true}};

constexpr char kPageStart[] =
    R"(<!doctype html><html lang="en"><head><meta charset="utf-8">)"
    R"(<meta name="viewport" content="width=device-width, initial-scale=1"><title>Solar Monitor setup</title><style>)"
    ":root{color-scheme:light dark;--page:#f2f1ec;--card:#fcfcfb;--ink:#0b0b0b;--muted:#65645f;--line:#898781;"
    "--solar:#b8420f;--bad:#b32626}"
    "@media(prefers-color-scheme:dark){:root{--page:#121211;--card:#1d1d1b;--ink:#f4f3ef;--muted:#b0aea6;"
    "--solar:#eb6834;--bad:#ff8a8a}}"
    "body{margin:0;background:var(--page);color:var(--ink);font:1.0625rem/1.5 system-ui,sans-serif}"
    "main{max-width:30rem;margin:auto;padding:1.25rem 1rem 3rem}h1{font-size:1.6rem;margin:.5rem 0}"
    "fieldset{border:0;margin:1rem 0;padding:1rem;border-radius:1rem;background:var(--card)}"
    "legend{float:left;width:100%;padding:0;font-size:1.2rem;font-weight:600}legend+*{clear:both}"
    "label{display:block;margin-top:.9rem;font-weight:600}small{display:block;color:var(--muted);font-size:.9rem}"
    "input,select{box-sizing:border-box;width:100%;min-height:3rem;margin-top:.25rem;padding:.5rem .75rem;"
    "border:1px solid var(--line);border-radius:.6rem;background:var(--page);color:var(--ink);font:inherit}"
    "button{width:100%;min-height:3.25rem;border:0;border-radius:.8rem;background:var(--solar);color:#fff;"
    "font:600 1.1rem system-ui,sans-serif}"
    "[role=alert]{padding:.75rem 1rem;border:2px solid var(--bad);border-radius:.8rem;color:var(--bad);font-weight:600}"
    "</style></head><body><main>";
constexpr char kPageEnd[] = "</main></body></html>";

template <size_t N>
bool read_trimmed(std::string_view form, std::string_view name, Text<N>& value) {
    Text<N> text;
    if (read_field(form, name, text) == Field::kBad) return false;
    value.assign(trimmed(text.view()));
    return true;
}

bool is_port(std::string_view text) {
    const std::optional<int> port = parse_digits(text);
    return port && *port > 0 && *port <= 65'535;
}

bool is_home_address(std::string_view address) {
    const size_t colon = address.find(':');
    if (colon != std::string_view::npos && !is_port(address.substr(colon + 1))) return false;
    const std::string_view name = address.substr(0, colon);
    if (const std::optional<uint32_t> ip = parse_ipv4(name)) {
        return *ip >> 24 == 10 || *ip >> 20 == 0xAC1 || *ip >> 16 == 0xC0A8;
    }
    return is_local_name(name) &&
           std::all_of(name.begin(), name.end(), [](char c) { return is_letter_or_digit(c) || c == '-' || c == '.'; });
}

template <size_t NameSize, size_t PasswordSize>
bool read_password(std::string_view form, std::string_view field, const Text<NameSize>& name,
                   const Text<NameSize>& old_name, Text<PasswordSize>& password) {
    Text<PasswordSize> typed;
    if (read_field(form, field, typed) == Field::kBad) return false;
    if (!typed.empty() || name != old_name) password = typed;
    return true;
}

void write_value(Out& out, std::string_view value) {
    out.put(R"( value=")");
    out.put_html(value);
    out.put(R"(">)");
}

void write_password(Out& out, std::string_view name, std::string_view saved_for) {
    out.put(R"(<input type="password" autocomplete="off" id=")");
    out.put(name);
    out.put(R"(" name=")");
    out.put(name);
    out.put(R"(">)");
    if (saved_for.empty()) return;
    out.put("<small>Leave it empty to keep the saved password of ");
    out.put_html(saved_for);
    out.put(".</small>");
}

void write_option(Out& out, std::string_view value, std::string_view label, std::string_view chosen) {
    out.put(R"(<option value=")");
    out.put(value);
    out.put(value == chosen ? R"(" selected>)" : R"(">)");
    out.put_html(label);
    out.put("</option>");
}

void write_zones(Out& out, std::string_view chosen) {
    out.put(R"(<select id="zone" name="zone" required><option value="">Choose</option>)");
    for (int i = 0; i < TimeZone::count(); ++i) {
        write_option(out, TimeZone::at(i).name(), TimeZone::at(i).label(), chosen);
    }
    out.put("</select>");
}

/// The boards with this chip, and the displays that any board can be connected to.
void write_displays(Out& out, Chip chip, std::string_view chosen) {
    out.put(R"(<select id="display" name="display">)");
    write_option(out, "", "None", chosen);
    for (int i = 0; i < Display::count(); ++i) {
        const Display& display = Display::at(i);
        if (display.chip == chip || display.chip == Chip::kAny) write_option(out, display.name, display.label, chosen);
    }
    out.put("</select>");
}

bool share_a_pin(const CardPins& card, const DisplayPins& display) {
    const uint8_t used[] = {card.cs, card.sck, card.mosi, card.miso};
    const uint8_t wanted[] = {display.cs, display.sck, display.mosi, display.dc, display.reset, display.light};
    return std::find_first_of(std::begin(used), std::end(used), std::begin(wanted), std::end(wanted)) != std::end(used);
}

}

bool Settings::complete() const {
    return !wifi_name.empty() && serial.view().size() >= kPasswordLength && TimeZone::find(zone.view());
}

bool Settings::has_same_pge_login(const Settings& other) const {
    return pge_username == other.pge_username && pge_password == other.pge_password && pge_account == other.pge_account;
}

ChosenDisplay chosen_display(const Settings& settings) {
    const Display* const display = Display::find(settings.display.view());
    const auto* const fix = std::find_if(std::begin(kColorFixes), std::end(kColorFixes), [&](const ColorFix& one) {
        return settings.display_colors.view() == one.name;
    });
    if (!display || fix == std::end(kColorFixes)) return {};
    const std::optional<DisplayPins> pins =
        display->pins.cs == kNoPin ? parse_display_pins(settings.display_pins.view()) : display->pins;
    if (!pins) return {};
    return {display, *pins, display->inverted != fix->inverted, fix->swapped};
}

const char* read_setup_form(std::string_view form, Settings& settings) {
    const Settings old = settings;
    const Field wifi_name = read_field(form, "wifi_name", settings.wifi_name);
    const bool wifi_password =
        read_password(form, "wifi_password", settings.wifi_name, old.wifi_name, settings.wifi_password);
    const bool serial = read_trimmed(form, "serial", settings.serial);
    const bool pvs_address = read_trimmed(form, "pvs_address", settings.pvs_address);
    const bool site_name = read_trimmed(form, "site_name", settings.site_name);
    const bool zone = read_trimmed(form, "zone", settings.zone);
    const bool username = read_trimmed(form, "username", settings.username);
    const bool password = read_password(form, "password", settings.username, old.username, settings.password);
    const bool card_pins = read_trimmed(form, "card_pins", settings.card_pins);
    const bool display = read_trimmed(form, "display", settings.display);
    const bool display_pins = read_trimmed(form, "display_pins", settings.display_pins);
    const bool display_colors = read_trimmed(form, "display_colors", settings.display_colors);
    const bool pge_username = read_trimmed(form, "pge_username", settings.pge_username);
    const bool pge_password =
        read_password(form, "pge_password", settings.pge_username, old.pge_username, settings.pge_password);
    const bool pge_account = read_trimmed(form, "pge_account", settings.pge_account);

    if (wifi_name != Field::kRead || settings.wifi_name.empty()) return "Type the name of your home's Wi-Fi network.";
    const size_t length = settings.wifi_password.view().size();
    if (!wifi_password || length > 63 || (length > 0 && length < kMinWifiPassword)) {
        return "A Wi-Fi password has 8 to 63 characters. Leave it empty only for a network without a password.";
    }
    const std::string_view digits = settings.serial.view();
    if (!serial || digits.size() < kPasswordLength || !std::all_of(digits.begin(), digits.end(), is_letter_or_digit)) {
        return "The serial number of the PVS has 5 to 23 letters and digits.";
    }
    if (!pvs_address || !(settings.pvs_address.empty() || is_home_address(settings.pvs_address.view()))) {
        return "The address of the PVS must be one on your home network, such as 192.168.1.50. "
               "Leave it empty if you don't know it.";
    }
    if (!site_name) return "The name of your solar system is too long.";
    if (settings.site_name.empty()) settings.site_name.assign(kDefaultSiteName);
    if (!zone || !TimeZone::find(settings.zone.view())) return "Choose your time zone.";
    if (!username || !password) return "The username and the password for the dashboard can have up to 63 characters.";
    if (settings.username.empty() != settings.password.empty()) {
        return "To sign in on the dashboard, type both a username and a password. Leave both empty to do without.";
    }
    if (!card_pins || !(settings.card_pins.empty() || parse_card_pins(settings.card_pins.view()))) {
        return "For an SD card, type the four different GPIO numbers of CS, SCK, MOSI and MISO, with commas between "
               "them. Leave it empty without a card.";
    }
    if (!display || !display_pins || !display_colors ||
        !(settings.display.empty() || chosen_display(settings).display)) {
        return "For a display that is not part of a board, type the six GPIO numbers of CS, SCK, MOSI, DC, reset and "
               "light, with commas between them. Type - for a reset or light that is not connected.";
    }
    if (!pge_username || !pge_password || !pge_account) {
        return "The username and the password of pge.com can have up to 63 characters here, and the account number 23.";
    }
    if (settings.pge_username.empty() != settings.pge_password.empty()) {
        return "For the check against PG&E, type both the username and the password of pge.com. Leave both empty to do "
               "without.";
    }
    return nullptr;
}

const char* SetupSite::pins_error(const Settings& typed) const {
    const std::optional<CardPins> card = parse_card_pins(typed.card_pins.view());
    if (card && !card_usable_(*card)) return "This board can't use those pins for an SD card.";
    const ChosenDisplay chosen = chosen_display(typed);
    if (!chosen.display) return nullptr;
    if (!display_usable_(chosen.pins)) return "This board can't use those pins for a display.";
    if (!card) return nullptr;
    if (chip_ == Chip::kEsp32C3 || chip_ == Chip::kEsp32C6) {
        return "This firmware can't use a display and an SD card together on this chip.";
    }
    return share_a_pin(*card, chosen.pins) ? "The display and the SD card can't use the same pins." : nullptr;
}

bool SetupSite::answer(const Request& request, Response& response) {
    const bool is_page = request.target == "/" && allowed_host(request.host);
    if (is_page && request.method == Method::kPost && same_origin(request)) {
        Settings typed = settings_;
        const char* error =
            request.body_too_large ? "That is too much text." : read_setup_form(request.body, typed);
        if (!error) error = pins_error(typed);
        if (!error && !save_(typed)) error = "The board could not save the settings. Try once more.";
        if (error) {
            send_page(response, typed, error);
            return false;
        }
        send_done_page(response);
        return true;
    }
    if (is_page && (request.method == Method::kGet || request.method == Method::kHead)) {
        send_page(response, settings_, nullptr);
    } else {
        Text<48> page(address_);
        page.append("/");
        redirect(response, page.view());
    }
    return false;
}

void SetupSite::send_page(Response& response, const Settings& typed, const char* error) const {
    response.start(200, kHtmlType, kNoStore, "");
    Out out(response);
    out.put(kPageStart);
    out.put("<h1>Solar Monitor setup</h1>");
    if (error) {
        out.put(R"(<p role="alert">)");
        out.put_html(error);
        out.put(" Then type any passwords again.</p>");
    }
    out.put(R"(<form method="post" action="/"><fieldset><legend>Your home's Wi-Fi</legend>)"
            R"(<label for="wifi_name">Network name</label><input id="wifi_name" name="wifi_name" required )"
            R"(maxlength="32" list="networks" autocomplete="off" autocapitalize="none" autocorrect="off")");
    write_value(out, typed.wifi_name.view());
    out.put(R"(<datalist id="networks">)");
    for (int i = 0; i < networks_.count; ++i) {
        out.put("<option");
        write_value(out, networks_.names[i].view());
    }
    out.put(R"(</datalist><label for="wifi_password">Wi-Fi password</label>)");
    write_password(out, "wifi_password", settings_.wifi_password.empty() ? "" : settings_.wifi_name.view());
    out.put(R"(</fieldset><fieldset><legend>Your solar system</legend><label for="serial">Serial number of the PVS)"
            R"(<small>On its label, or in the SunPower app.</small></label>)"
            R"(<input id="serial" name="serial" required minlength="5" maxlength="23" autocomplete="off" )"
            R"(autocapitalize="characters" autocorrect="off")");
    write_value(out, typed.serial.view());
    out.put(R"(<label for="pvs_address">Address of the PVS<small>Leave it empty: the board finds it by itself.</small>)"
            R"(</label><input id="pvs_address" name="pvs_address" maxlength="63" autocomplete="off" )"
            R"(autocapitalize="none" autocorrect="off")");
    write_value(out, typed.pvs_address.view());
    out.put(R"(<label for="site_name">Name on the dashboard</label>)"
            R"(<input id="site_name" name="site_name" maxlength="63" autocomplete="off")");
    write_value(out, typed.site_name.empty() ? kDefaultSiteName : typed.site_name.view());
    out.put(R"(<label for="zone">Time zone</label>)");
    write_zones(out, typed.zone.view());
    out.put(R"(</fieldset><fieldset><legend>Sign-in for the dashboard</legend><p>Without one, everyone on your )"
            R"(Wi-Fi can see the dashboard. Leave both empty for that.</p><label for="username">Username</label>)"
            R"(<input id="username" name="username" maxlength="63" autocomplete="off" autocapitalize="none" )"
            R"(autocorrect="off")");
    write_value(out, typed.username.view());
    out.put(R"(<label for="password">Password</label>)");
    write_password(out, "password", settings_.username.view());
    out.put(R"(</fieldset><fieldset><legend>SD card</legend><p>Only if you connected a card reader. The card then )"
            R"(gets every reading.</p><label for="card_pins">Pins of CS, SCK, MOSI and MISO<small>The usual ones are )");
    out.put(usual_pins_);
    out.put(R"(. Leave it empty without a card.</small></label><input id="card_pins" name="card_pins" maxlength="23" )"
            R"(autocomplete="off")");
    write_value(out, typed.card_pins.view());
    out.put(R"(</fieldset><fieldset><legend>Display</legend><p>Only for a board with a small color display. It shows )"
            R"(what your home makes and uses now.</p><label for="display">Board or display</label>)");
    write_displays(out, chip_, typed.display.view());
    out.put(R"(<label for="display_pins">Pins of CS, SCK, MOSI, DC, reset and light<small>Only for "Another one". )"
            R"(Type - for a reset or light that is not connected.</small></label><input id="display_pins" )"
            R"(name="display_pins" maxlength="31" autocomplete="off")");
    write_value(out, typed.display_pins.view());
    out.put(R"(<label for="display_colors">Its colors</label>)"
            R"(<select id="display_colors" name="display_colors">)");
    for (const ColorFix& fix : kColorFixes) write_option(out, fix.name, fix.label, typed.display_colors.view());
    out.put(R"(</select></fieldset><fieldset><legend>Check against PG&amp;E</legend><p>Once a day, the board can )"
            R"(sign in to pge.com and compare PG&amp;E's meter with the PVS. Leave all of this empty to do without.</p>)"
            R"(<p>Anyone )"
            R"(who takes the board can read this password from it, as they can the Wi-Fi password.</p>)"
            R"(<label for="pge_username">Username for pge.com</label><input id="pge_username" name="pge_username" )"
            R"(maxlength="63" autocomplete="off" autocapitalize="none" autocorrect="off")");
    write_value(out, typed.pge_username.view());
    out.put(R"(<label for="pge_password">Password for pge.com</label>)");
    write_password(out, "pge_password", settings_.pge_username.view());
    out.put(R"(<label for="pge_account">Account number<small>Only if your login has more than one electric account. )"
            R"(The last digits are enough.</small></label><input id="pge_account" name="pge_account" maxlength="23" )"
            R"(autocomplete="off")");
    write_value(out, typed.pge_account.view());
    out.put(R"(</fieldset><button type="submit">Save and start</button></form>)");
    out.put(kPageEnd);
    out.finish();
}

void SetupSite::send_done_page(Response& response) const {
    response.start(200, kHtmlType, kNoStore, "");
    Out out(response);
    out.put(kPageStart);
    out.put("<h1>Saved</h1><p>The board restarts now and joins your home's Wi-Fi. Connect this phone to it too, and "
            R"(after a minute open <a href=")");
    out.put(home_url_);
    out.put(R"(">)");
    out.put(home_url_);
    out.put("</a>.</p><p>If the dashboard doesn't open, a setting may be wrong, such as the Wi-Fi password. Hold the "
            "board's BOOT button for 5 seconds to come back to this page.</p>");
    out.put(kPageEnd);
    out.finish();
}

}
