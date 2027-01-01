#include "solar/setup.hpp"

#include <string>

#include "expect.hpp"
#include "fake_response.hpp"
#include "solar/timezone.hpp"

using namespace solar;

namespace {

constexpr std::string_view kGood =
    "wifi_name=Home+Net&wifi_password=made-up-pass&serial=+ZT000000000000X1234+&pvs_address=&site_name=&"
    "zone=America%2FLos_Angeles&username=&password=";

Settings saved() {
    Settings settings;
    EXPECT(!read_setup_form(kGood, settings));
    return settings;
}

std::string with(std::string_view name, std::string_view value) {
    std::string form(kGood);
    const size_t start = form.find(std::string(name) + "=") + name.size() + 1;
    return form.replace(start, form.find('&', start) - start, value);
}

bool has(const std::string& text, std::string_view part) { return text.find(part) != std::string::npos; }

void test_a_good_form() {
    EXPECT(!Settings().complete());
    const Settings settings = saved();
    EXPECT(settings.complete());
    EXPECT(settings.wifi_name.view() == "Home Net");
    EXPECT(settings.wifi_password.view() == "made-up-pass");
    EXPECT(settings.serial.view() == "ZT000000000000X1234");
    EXPECT(settings.site_name.view() == "Our Solar");
}

void test_what_is_refused() {
    const auto refused = [](const std::string& form) {
        Settings settings;
        return read_setup_form(form, settings) != nullptr;
    };
    EXPECT(refused(""));
    EXPECT(refused(with("wifi_name", "")));
    EXPECT(refused(with("wifi_name", std::string(33, 'x'))));
    EXPECT(!refused(with("wifi_name", std::string(32, 'x'))));
    EXPECT(!refused(with("wifi_password", "")));
    EXPECT(refused(with("wifi_password", "1234567")));
    EXPECT(!refused(with("wifi_password", std::string(63, 'x'))));
    EXPECT(refused(with("wifi_password", std::string(64, 'x'))));
    EXPECT(refused(with("wifi_password", std::string(65, 'x'))));
    EXPECT(refused(with("serial", "1234")));
    EXPECT(!refused(with("serial", "X1234")));
    EXPECT(refused(with("serial", "X12-34")));
    EXPECT(refused(with("serial", std::string(24, '1'))));
    EXPECT(!refused(std::string(kGood) + "&card_pins=5,18,+23,19"));
    EXPECT(refused(std::string(kGood) + "&card_pins=5,18,23"));
    EXPECT(refused(std::string(kGood) + "&card_pins=5,18,23,19,20,21,22,23"));
    EXPECT(refused(with("zone", "")));
    EXPECT(refused(with("zone", "America%2FSt_Johns")));
    EXPECT(refused(with("username", "family")));
    EXPECT(refused(std::string(kGood) + "secret"));
    EXPECT(!refused(with("username", "family") + "secret"));
    EXPECT(!refused(std::string(kGood) + "&pge_username=jo&pge_password=+a%26b+&pge_account=123-4"));
    EXPECT(refused(std::string(kGood) + "&pge_username=jo&pge_password="));
    EXPECT(refused(std::string(kGood) + "&pge_username=+&pge_password=x"));
    EXPECT(refused(std::string(kGood) + "&pge_username=jo&pge_password=" + std::string(64, 'x')));
    EXPECT(refused(std::string(kGood) + "&pge_username=jo&pge_password=x&pge_account=" + std::string(24, '1')));
}

void test_the_pvs_address_is_on_the_home_network() {
    const auto accepted = [](std::string_view address) {
        Settings settings;
        return !read_setup_form(with("pvs_address", address), settings);
    };
    for (const char* address : {"192.168.1.50", "10.0.2.2:18443", "172.16.0.1", "172.31.255.255", "pvs.local",
                                "my-pvs.local:443"}) {
        EXPECT(accepted(address));
    }
    for (const char* address : {"8.8.8.8", "172.32.0.1", "172.15.0.1", "192.169.1.1", "pvs.example.com", ".local",
                                "192.168.1.50:", "192.168.1.50:0", "192.168.1.50:65536", "192.168.1.50:99999999999",
                                "evil.example/x.local", "192.168.1.50/x"}) {
        EXPECT(!accepted(address));
    }
}

void test_blank_passwords_stay_with_their_name() {
    Settings settings = saved();
    EXPECT(!read_setup_form(with("wifi_password", ""), settings));
    EXPECT(settings.wifi_password.view() == "made-up-pass");
    std::string other = with("wifi_password", "");
    other.replace(other.find("Home+Net"), 8, "Open+Net");
    EXPECT(!read_setup_form(other, settings));
    EXPECT(settings.wifi_password.empty());

    EXPECT(!read_setup_form(with("username", "family") + "secret", settings));
    EXPECT(!read_setup_form(with("username", "family"), settings));
    EXPECT(settings.password.view() == "secret");
    EXPECT(read_setup_form(with("username", "parents"), settings));
    settings = saved();
    EXPECT(!read_setup_form(kGood, settings));
    EXPECT(settings.password.empty());
}

void test_the_pge_login() {
    Settings settings = saved();
    EXPECT(settings.has_same_pge_login(Settings()));
    EXPECT(!read_setup_form(std::string(kGood) + "&pge_username=+jo+&pge_password=+a%26b+&pge_account=12", settings));
    EXPECT(settings.pge_username.view() == "jo" && settings.pge_password.view() == " a&b ");
    Settings next = settings;
    EXPECT(!read_setup_form(with("site_name", "Other") + "&pge_username=jo&pge_password=&pge_account=12", next));
    EXPECT(next.pge_password == settings.pge_password && next.has_same_pge_login(settings));
    EXPECT(!read_setup_form(std::string(kGood) + "&pge_username=jo&pge_password=&pge_account=34", next));
    EXPECT(!next.has_same_pge_login(settings));
    EXPECT(!read_setup_form(std::string(kGood) + "&pge_username=&pge_password=&pge_account=", next));
    EXPECT(next.pge_password.empty() && next.has_same_pge_login(Settings()));
}

Settings g_saved;
bool g_can_save = true;
bool save(const Settings& settings) {
    if (g_can_save) g_saved = settings;
    return g_can_save;
}

struct Site {
    explicit Site(Chip board_chip = Chip::kEsp32) : chip(board_chip) {}

    Settings settings;
    Text<33> networks[2] = {Text<33>("Caf\xC3\xA9 <1>"), Text<33>("Home Net")};
    Chip chip;
    SetupSite site{settings, {networks, 2}, "http://192.168.4.1", "http://solar-monitor.local", "5, 18, 23, 19", chip,
                   [](const CardPins& pins) { return pins.cs != 6; },
                   [](const DisplayPins& pins) { return pins.cs != 6; }, save};
    FakeResponse response;

    bool ask(Method method, std::string_view target, std::string_view host, std::string_view body = "",
             std::optional<std::string_view> origin = std::nullopt) {
        response = {};
        Request request;
        request.body_too_large = body.size() > kMaxBodyBytes;
        request.method = method;
        request.target = target;
        request.host = host;
        request.body = body;
        request.origin = origin;
        return site.answer(request, response);
    }
};

void test_the_page() {
    Site site;
    EXPECT(!site.ask(Method::kGet, "/", "192.168.4.1"));
    EXPECT(site.response.status == 200);
    EXPECT(has(site.response.body, "<option value=\"Caf\xC3\xA9 &lt;1&gt;\">"));
    EXPECT(has(site.response.body, "<option value=\"America/Los_Angeles\">"));
    EXPECT(!has(site.response.body, "keep the saved password"));
    EXPECT(!has(site.response.body, "role=\"alert\">"));
}

void test_other_addresses_lead_to_the_page() {
    Site site;
    for (const char* target : {"/generate_204", "/hotspot-detect.html", "/api/now", "/?x"}) {
        EXPECT(!site.ask(Method::kGet, target, "192.168.4.1"));
        EXPECT(site.response.status == 303 && site.response.headers == "Location: http://192.168.4.1/\r\n");
    }
    site.ask(Method::kGet, "/", "captive.apple.com");
    EXPECT(site.response.status == 303);
}

void test_only_its_own_form_saves() {
    Site site;
    EXPECT(!site.ask(Method::kPost, "/", "192.168.4.1", kGood, "http://evil.example"));
    EXPECT(!site.ask(Method::kPost, "/", "evil.example", kGood, "http://evil.example"));
    EXPECT(!site.ask(Method::kPost, "/save", "192.168.4.1", kGood));
    EXPECT(!site.ask(Method::kOther, "/", "192.168.4.1", kGood));
    EXPECT(!g_saved.complete());
    EXPECT(site.ask(Method::kPost, "/", "192.168.4.1", kGood, "http://192.168.4.1"));
    EXPECT(g_saved.complete());
    EXPECT(has(site.response.body, "http://solar-monitor.local"));
}

void test_a_mistake_keeps_what_was_typed_but_saves_nothing() {
    Site site;
    site.settings = saved();
    EXPECT(!site.ask(Method::kPost, "/", "192.168.4.1", with("serial", "%22%3E1") + "&site_name=x"));
    EXPECT(!g_saved.complete());
    EXPECT(has(site.response.body, "The serial number of the PVS has 5 to 23 letters and digits."));
    EXPECT(has(site.response.body, "value=\"&quot;&gt;1\""));
    EXPECT(has(site.response.body, "keep the saved password of Home Net"));
    EXPECT(!has(site.response.body, "made-up-pass"));
}

void test_the_display() {
    Settings settings;
    const auto read = [&](const char* fields) { return !read_setup_form(std::string(kGood) + fields, settings); };
    EXPECT(read("") && !chosen_display(settings).display);
    EXPECT(read("&display=cyd"));
    ChosenDisplay chosen = chosen_display(settings);
    EXPECT(chosen.display == Display::find("cyd") && chosen.pins.dc == 2);
    EXPECT(!chosen.inverted && !chosen.red_and_blue_swapped);
    EXPECT(read("&display=t-display&display_colors=both"));
    chosen = chosen_display(settings);
    EXPECT(!chosen.inverted && chosen.red_and_blue_swapped);
    EXPECT(read("&display=st7789&display_pins=5,18,23,16,-,-&display_colors=invert"));
    chosen = chosen_display(settings);
    EXPECT(chosen.pins.dc == 16 && chosen.pins.light == kNoPin && !chosen.inverted && !chosen.red_and_blue_swapped);

    EXPECT(!read("&display=nonsense"));
    EXPECT(!read("&display=cyd&display_colors=nonsense"));
    EXPECT(!read("&display=st7789"));
    EXPECT(!read("&display=st7789&display_pins=5,18,23,16"));
    EXPECT(read("&display_pins=nonsense") && !chosen_display(settings).display);
}

void test_only_displays_for_this_chip_are_offered() {
    const auto offers = [](Chip chip, std::string_view name) {
        Site site(chip);
        site.ask(Method::kGet, "/", "192.168.4.1");
        return has(site.response.body, "<option value=\"" + std::string(name) + "\">");
    };
    EXPECT(offers(Chip::kEsp32, "cyd") && !offers(Chip::kEsp32, "c6-lcd-1.47"));
    EXPECT(offers(Chip::kEsp32C6, "c6-lcd-1.47") && !offers(Chip::kEsp32C6, "cyd"));
    EXPECT(offers(Chip::kEsp32, "ili9341") && offers(Chip::kEsp32C3, "ili9341"));
}

void test_pins_that_a_display_cannot_have() {
    const auto error = [](Chip chip, std::string_view fields, std::string_view expected) {
        Site site(chip);
        EXPECT(!site.ask(Method::kPost, "/", "192.168.4.1", std::string(kGood) + std::string(fields)));
        return has(site.response.body, expected);
    };
    EXPECT(error(Chip::kEsp32, "&display=ili9341&display_pins=6,14,13,2,-,21", "use those pins for a display."));
    EXPECT(error(Chip::kEsp32, "&display=t-display&card_pins=5,18,23,19", "use the same pins."));
    for (const Chip chip : {Chip::kEsp32C3, Chip::kEsp32C6}) {
        EXPECT(error(chip, "&display=st7789&display_pins=1,2,3,4,-,-&card_pins=5,18,23,19", "together on this chip."));
    }
    Site site;
    EXPECT(site.ask(Method::kPost, "/", "192.168.4.1", std::string(kGood) + "&display=cyd&card_pins=5,18,23,19"));
    EXPECT(chosen_display(g_saved).display && parse_card_pins(g_saved.card_pins.view()));
    g_saved = {};
}

void test_other_mistakes() {
    Site site;
    EXPECT(!site.ask(Method::kPost, "/", "192.168.4.1", std::string(kGood) + "&card_pins=6,7,8,9"));
    EXPECT(has(site.response.body, "use those pins for an SD card."));
    EXPECT(!site.ask(Method::kPost, "/", "192.168.4.1", std::string(kMaxBodyBytes + 1, 'x')));
    EXPECT(has(site.response.body, "That is too much text."));
    g_can_save = false;
    EXPECT(!site.ask(Method::kPost, "/", "192.168.4.1", kGood));
    EXPECT(has(site.response.body, "could not save the settings"));
    EXPECT(!g_saved.complete());
    g_can_save = true;
}

}

int main() {
    test_the_pge_login();
    test_a_good_form();
    test_what_is_refused();
    test_the_pvs_address_is_on_the_home_network();
    test_blank_passwords_stay_with_their_name();
    test_the_page();
    test_other_addresses_lead_to_the_page();
    test_a_mistake_keeps_what_was_typed_but_saves_nothing();
    test_the_display();
    test_only_displays_for_this_chip_are_offered();
    test_pins_that_a_display_cannot_have();
    test_other_mistakes();
    test_only_its_own_form_saves();
}
