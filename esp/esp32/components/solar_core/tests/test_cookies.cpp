#include <random>
#include <string>

#include "expect.hpp"
#include "solar/cookies.hpp"

using namespace solar;

namespace {

constexpr Time kNow = 1'794'476'745;
constexpr char kHost[] = "myaccount.pge.com";

struct Jar {
    CookieJar jar;
    bool store(std::string_view header, std::string_view host = kHost, std::string_view path = "/myaccount/s/") {
        return jar.store(host, path, header, kNow);
    }
    std::string sent(std::string_view host = kHost, std::string_view path = "/") const {
        std::string line;
        for (size_t at = 0; const auto cookie = jar.next(host, path, at);) line += std::string(*cookie) + ";";
        return line;
    }
};

void test_only_for_the_host_that_set_them() {
    Jar jar;
    EXPECT(jar.store("own=1; path=/"));
    EXPECT(jar.store("all=2; Domain=.PGE.com; Path=/; Secure; HttpOnly"));
    EXPECT(jar.sent() == "own=1;all=2;");
    EXPECT(jar.sent("MyAccount.PGE.com") == "own=1;all=2;");
    for (const char* host : {"pge.com", "other.pge.com", "www.myaccount.pge.com"}) EXPECT(jar.sent(host) == "all=2;");
    for (const char* host : {"pge.opower.com", "evilpge.com", "pge.com.evil.com", "com", ""}) {
        EXPECT(jar.sent(host).empty());
    }
}

void test_refuses_domains_of_others() {
    Jar jar;
    for (const char* domain : {"pge.opower.com", "com", ".com", "www.myaccount.pge.com", "account.pge.com"}) {
        EXPECT(jar.store(std::string("a=1; path=/; domain=") + domain));
    }
    EXPECT(jar.sent().empty() && jar.sent("pge.opower.com").empty());
}

void test_paths() {
    Jar jar;
    jar.store("deep=1");
    jar.store("apex=2; path=/myaccount/apex");
    EXPECT(jar.sent() == "");
    EXPECT(jar.sent(kHost, "/myaccount/s/x") == "deep=1;");
    EXPECT(jar.sent(kHost, "/myaccount/s") == "deep=1;");
    EXPECT(jar.sent(kHost, "/myaccount/apex/page") == "apex=2;");
    EXPECT(jar.sent(kHost, "/myaccount/apexes") == "");
}

void test_a_new_value_replaces_the_old_one() {
    Jar jar;
    jar.store("a=1; path=/");
    jar.store("b=2; path=/");
    jar.store("a=longer=3; path=/");
    EXPECT(jar.sent() == "a=longer=3;b=2;");
    jar.store("a=4; path=/x");
    EXPECT(jar.sent(kHost, "/x") == "a=longer=3;b=2;a=4;");
    EXPECT(jar.jar.value_of("a") == "longer=3" && jar.jar.value_of("c").empty());
}

void test_expired_ones_go() {
    for (const char* end : {"Max-Age=0", "max-age=-1", "Expires=Thu, 01 Jan 1970 00:00:00 GMT",
                            "expires=Wed, 11-Nov-2026 23:05:44 GMT; secure", "Expires=Wed, 09-Jun-99 10:18:14 GMT"}) {
        Jar jar;
        jar.store("a=1; path=/");
        EXPECT(jar.store(std::string("a=; path=/; ") + end) && jar.sent().empty());
    }
    for (const char* end : {"Max-Age=60; Expires=Thu, 01 Jan 1970 00:00:00 GMT", "Expires=Wed, 11 Nov 2037 00:00:00 GMT",
                            "Expires=Wed, 09-Jun-37 10:18:14 GMT", "Expires=soon", "Expires=", "Max-Age="}) {
        Jar jar;
        EXPECT(jar.store(std::string("a=1; path=/; ") + end) && jar.sent() == "a=1;");
    }
}

void test_a_full_jar_keeps_what_it_has() {
    Jar jar;
    EXPECT(jar.store("a=1; path=/"));
    EXPECT(!jar.store("b=" + std::string(CookieJar::kBytes, 'x') + "; path=/"));
    int stored = 0;
    while (jar.store("c" + std::to_string(stored) + "=" + std::string(500, 'x') + "; path=/")) ++stored;
    EXPECT(stored == 8 && jar.sent().substr(0, 4) == "a=1;");
}

void test_survives_any_bytes() {
    std::mt19937 random(4);
    constexpr std::string_view kLikely = "a=;, -:.1/";
    constexpr const char* kParts[] = {"path=/", "domain=.pge.com", "expires=Thu, 01 Jan 2099 00:00:00 GMT", "max-age=", ";"};
    Jar jar;
    for (int round = 0; round < 50'000; ++round) {
        std::string header;
        for (int i = random() % 12; i > 0; --i) {
            header += random() % 4   ? std::string(1, kLikely[random() % kLikely.size()])
                      : random() % 2 ? std::string(kParts[random() % 5])
                                     : std::string(1, static_cast<char>(random()));
        }
        jar.store(header);
        if (round % 100 == 0) jar.sent();
    }
}

}

int main() {
    test_only_for_the_host_that_set_them();
    test_refuses_domains_of_others();
    test_paths();
    test_a_new_value_replaces_the_old_one();
    test_expired_ones_go();
    test_a_full_jar_keeps_what_it_has();
    test_survives_any_bytes();
}
