#include "solar/http.hpp"

#include <string>

#include "expect.hpp"

using namespace solar;

namespace {

void test_hosts() {
    for (const char* host : {"127.0.0.1", "192.168.4.20:8080", "[::1]", "[fe80::1]:80", "localhost", "LOCALHOST:8080",
                             "Family-Mac.local", "family-mac.local:8080", "family-mac.local."}) {
        EXPECT(allowed_host(host));
    }
    EXPECT(allowed_host(std::nullopt));
    for (const char* host : {"attacker.example", "attacker.example:80", "local", ".local", "localhost.attacker.example",
                             "127.0.0.1.attacker.example", "family-mac.local.attacker.example", "[not-an-ip]", "[", "",
                             "1.2.3", "1.2.3.4.5", "1.2.3.256", "01.2.3.4", "1.2.3.", "2130706433"}) {
        EXPECT(!allowed_host(host));
    }
}

void test_origins() {
    const auto accepted = [](std::optional<std::string_view> origin, std::optional<std::string_view> fetch_site) {
        Request request;
        request.host = "Solar.local:80";
        request.origin = origin;
        request.fetch_site = fetch_site;
        return same_origin(request);
    };
    EXPECT(accepted(std::nullopt, std::nullopt));
    EXPECT(accepted("http://solar.local:80", std::nullopt));
    EXPECT(accepted("http://solar.local:80", "same-origin"));
    EXPECT(accepted("null", "same-origin"));
    EXPECT(accepted(std::nullopt, "none"));
    EXPECT(!accepted("null", std::nullopt));
    EXPECT(!accepted("null", "none"));
    EXPECT(!accepted("http://solar.local", std::nullopt));
    EXPECT(!accepted("http://evil.example", std::nullopt));
    EXPECT(!accepted("not a url", std::nullopt));
    EXPECT(!accepted("http://solar.local:80", "cross-site"));
    EXPECT(!accepted("http://solar.local:80", "same-site"));
}

void test_ipv4() {
    EXPECT(parse_ipv4("192.168.1.50") == 0xC0A80132);
    EXPECT(!parse_ipv4("192.168.1"));
}

void test_decoding() {
    char text[8];
    size_t length = 0;
    EXPECT(decode_url("a%2Fb+c%", false, text, sizeof text, length));
    EXPECT(std::string(text, length) == "a/b+c%");
    EXPECT(decode_url("a+%zz%4", true, text, sizeof text, length));
    EXPECT(std::string(text, length) == "a %zz%4");
    EXPECT(!decode_url("123456789", false, text, sizeof text, length));
    EXPECT(std::string(text, length) == "12345678");
}

void test_fields() {
    constexpr std::string_view kForm = "name&xname=1&name=Tom+%26+Jo&name=second&empty=&zero=a%00b&long=12345678";
    Text<16> name;
    EXPECT(read_field(kForm, "name", name) == Field::kRead);
    EXPECT(name.view() == "Tom & Jo");
    EXPECT(read_field(kForm, "missing", name) == Field::kMissing);
    EXPECT(read_field(kForm, "zero", name) == Field::kBad);
    EXPECT(name.view() == "Tom & Jo");
    EXPECT(read_field(kForm, "empty", name) == Field::kRead);
    EXPECT(name.empty());
    Text<8> seven;
    EXPECT(read_field(kForm, "long", seven) == Field::kBad);
    Text<9> eight;
    EXPECT(read_field(kForm, "long", eight) == Field::kRead);
}

}

int main() {
    test_hosts();
    test_origins();
    test_ipv4();
    test_decoding();
    test_fields();
}
