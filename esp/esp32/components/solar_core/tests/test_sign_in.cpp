#include "solar/sign_in.hpp"

#include <string>

#include "expect.hpp"
#include "text_sink.hpp"

using namespace solar;

namespace {

constexpr Time kNow = 1'800'000'000;
constexpr Digest kSecret = {1, 2, 3};
constexpr uint64_t kMinute = 60'000;

std::string hex(const Digest& digest) {
    std::string text;
    for (uint8_t byte : digest) {
        text += "0123456789abcdef"[byte >> 4];
        text += "0123456789abcdef"[byte & 15];
    }
    return text;
}

std::string sha256(std::string_view text) {
    Sha256 sha;
    sha.add(text);
    Digest digest;
    sha.finish(digest);
    return hex(digest);
}

Sessions sessions(std::string_view username = "family", std::string_view password = "sun shine 42") {
    Sessions result;
    result.begin(username, password, kSecret);
    return result;
}

std::string sent_back(const CookieText& cookie) {
    return std::string(cookie.view().substr(0, cookie.view().find(';')));
}

void test_published_digests() {
    EXPECT(sha256("") == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
    EXPECT(sha256("abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq") ==
           "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1");
    EXPECT(sha256(std::string(1'000'000, 'a')) == "cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0");
    Digest key;
    std::memset(key, 0x0b, sizeof key);
    std::memset(key + 20, 0, sizeof key - 20);
    Digest digest;
    hmac_sha256(key, "Hi There", digest);
    EXPECT(hex(digest) == "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7");
}

void test_credentials() {
    const Sessions login = sessions();
    EXPECT(login.credentials_match("family", "sun shine 42"));
    EXPECT(login.credentials_match(" FAMILY ", "sun shine 42"));
    for (const char* password : {"Sun shine 42", "sun shine 42 ", "sun shine", ""}) {
        EXPECT(!login.credentials_match("family", password));
    }
    EXPECT(!login.credentials_match("famliy", "sun shine 42"));
    EXPECT(!login.credentials_match("", "sun shine 42"));
}

void test_cookies_end_in_time() {
    const Sessions login = sessions();
    const CookieText short_one = login.cookie(false, kNow);
    EXPECT(short_one.view().find("; Path=/; HttpOnly; SameSite=Lax") != std::string_view::npos);
    EXPECT(short_one.view().find("Max-Age") == std::string_view::npos);
    EXPECT(login.signed_in(sent_back(short_one), kNow + kSessionSeconds - 1));
    EXPECT(!login.signed_in(sent_back(short_one), kNow + kSessionSeconds));
    const CookieText week = login.cookie(true, kNow);
    EXPECT(week.view().find("; Max-Age=604800") != std::string_view::npos);
    EXPECT(login.signed_in(sent_back(week), kNow + kRememberSeconds - 1));
    EXPECT(!login.signed_in(sent_back(week), kNow + kRememberSeconds));
}

void test_forged_cookies() {
    const Sessions login = sessions();
    const std::string good = sent_back(login.cookie(true, kNow));
    std::string changed = good;
    changed.back() = changed.back() == 'A' ? 'E' : 'A';
    std::string later = good;
    ++later[std::string("solar_session=18006").size() - 1];
    for (const std::string& cookie : {std::string(), std::string("solar_session="), changed, later, good + ".extra",
                                      good.substr(0, good.find('.')), std::string("solar_session=.x"),
                                      "other_" + good}) {
        EXPECT(!login.signed_in(cookie, kNow));
    }
    EXPECT(login.signed_in("theme=\"dark; broken; =x; " + good + "; other=1", kNow));
    EXPECT(login.signed_in("solar_session=stale.value; " + good, kNow));
    EXPECT(!sessions("family", "new password").signed_in(good, kNow));
    EXPECT(!sessions("parents").signed_in(good, kNow));
}

void test_sign_in_off() {
    const Sessions off = sessions("", "");
    EXPECT(!off.on());
    EXPECT(off.signed_in("", kNow));
}

void test_throttle() {
    Throttle throttle;
    const auto fail = [&](int times, uint64_t now) {
        while (times-- > 0) throttle.failed("192.168.1.20", now);
    };
    fail(4, 0);
    EXPECT(throttle.wait_seconds("192.168.1.20", 0) == 0);
    fail(1, 0);
    EXPECT(throttle.wait_seconds("192.168.1.20", 0) == 900);
    EXPECT(throttle.wait_seconds("192.168.1.20", 15 * kMinute - 1) == 1);
    EXPECT(throttle.wait_seconds("192.168.1.21", 0) == 0);
    EXPECT(throttle.wait_seconds("192.168.1.20", 15 * kMinute) == 0);
    fail(1, 16 * kMinute);
    EXPECT(throttle.wait_seconds("192.168.1.20", 16 * kMinute) == 0);
    fail(3, 16 * kMinute);
    throttle.succeeded("192.168.1.20");
    fail(4, 16 * kMinute);
    EXPECT(throttle.wait_seconds("192.168.1.20", 16 * kMinute) == 0);
}

void test_many_addresses_only_forget_the_oldest() {
    Throttle throttle;
    for (int address = 0; address <= 32; ++address) {
        for (int i = 0; i < 5; ++i) throttle.failed("10.0.0." + std::to_string(address), address + 1);
    }
    EXPECT(throttle.wait_seconds("10.0.0.0", 40) == 0);
    for (int address = 1; address <= 32; ++address) {
        EXPECT(throttle.wait_seconds("10.0.0." + std::to_string(address), 40) > 0);
    }
}

void test_wait_message() {
    EXPECT(wait_message(900).view() == "Too many wrong tries. Try again in 15 minutes.");
    EXPECT(wait_message(61).view() == "Too many wrong tries. Try again in 2 minutes.");
    EXPECT(wait_message(1).view() == "Too many wrong tries. Try again in 1 minute.");
}

void test_the_page_escapes_what_was_typed() {
    TextSink sink;
    Out out(sink);
    write_signin_page(out, "Wrong username or password.", "\"><script>x</script>", true);
    out.finish();
    EXPECT(sink.text.find("role=\"alert\">Wrong username or password.</p>") != std::string::npos);
    EXPECT(sink.text.find("value=\"&quot;&gt;&lt;script&gt;x&lt;/script&gt;\"") != std::string::npos);
    EXPECT(sink.text.find("<script") == std::string::npos);
    EXPECT(sink.text.find("value=\"1\" checked") != std::string::npos);
}

}

int main() {
    test_published_digests();
    test_credentials();
    test_cookies_end_in_time();
    test_forged_cookies();
    test_sign_in_off();
    test_throttle();
    test_many_addresses_only_forget_the_oldest();
    test_wait_message();
    test_the_page_escapes_what_was_typed();
}
