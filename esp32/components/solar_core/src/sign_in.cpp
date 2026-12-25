#include "solar/sign_in.hpp"

#include <algorithm>
#include <cstdio>
#include <iterator>

#include "text.hpp"

namespace solar {
namespace {

constexpr std::string_view kCookieName = "solar_session";
constexpr size_t kSignatureLength = 43;

uint32_t rotate(uint32_t value, int bits) { return value >> bits | value << (32 - bits); }

void digest_username(std::string_view username, Digest& digest) {
    Sha256 sha;
    for (char c : trimmed(username)) {
        c = lower(c);
        sha.add(&c, 1);
    }
    sha.finish(digest);
}

void digest_password(std::string_view password, Digest& digest) {
    Sha256 sha;
    sha.add(password);
    sha.finish(digest);
}

bool same_bytes(const void* a, const void* b, size_t length) {
    uint8_t difference = 0;
    for (size_t i = 0; i < length; ++i) {
        difference |= static_cast<const uint8_t*>(a)[i] ^ static_cast<const uint8_t*>(b)[i];
    }
    return difference == 0;
}

void sign(const Digest& key, std::string_view expires, char (&signature)[kSignatureLength]) {
    constexpr char kAlphabet[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    Digest digest;
    hmac_sha256(key, expires, digest);
    uint32_t bits = 0;
    int waiting = 0;
    size_t length = 0;
    for (uint8_t byte : digest) {
        bits = bits << 8 | byte;
        for (waiting += 8; waiting >= 6; waiting -= 6) signature[length++] = kAlphabet[bits >> (waiting - 6) & 63];
    }
    signature[length] = kAlphabet[bits << (6 - waiting) & 63];
}

}

void Sha256::block(const uint8_t* bytes) {
    static constexpr uint32_t kRounds[64] = {
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
        0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
        0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
        0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
        0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
        0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
        0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
        0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2};
    uint32_t words[16];
    for (int i = 0; i < 16; ++i) {
        words[i] = static_cast<uint32_t>(bytes[4 * i]) << 24 | bytes[4 * i + 1] << 16 | bytes[4 * i + 2] << 8 |
                   bytes[4 * i + 3];
    }
    uint32_t v[8];
    std::memcpy(v, state_, sizeof v);
    for (int i = 0; i < 64; ++i) {
        uint32_t& word = words[i & 15];
        if (i >= 16) {
            const uint32_t early = words[(i - 15) & 15];
            const uint32_t late = words[(i - 2) & 15];
            word += (rotate(early, 7) ^ rotate(early, 18) ^ early >> 3) + words[(i - 7) & 15] +
                    (rotate(late, 17) ^ rotate(late, 19) ^ late >> 10);
        }
        const uint32_t t1 = v[7] + (rotate(v[4], 6) ^ rotate(v[4], 11) ^ rotate(v[4], 25)) +
                            ((v[4] & v[5]) ^ (~v[4] & v[6])) + kRounds[i] + word;
        const uint32_t t2 = (rotate(v[0], 2) ^ rotate(v[0], 13) ^ rotate(v[0], 22)) +
                            ((v[0] & v[1]) ^ (v[0] & v[2]) ^ (v[1] & v[2]));
        std::memmove(v + 1, v, 7 * sizeof v[0]);
        v[4] += t1;
        v[0] = t1 + t2;
    }
    for (int i = 0; i < 8; ++i) state_[i] += v[i];
}

void Sha256::add(const void* bytes, size_t length) {
    const auto* data = static_cast<const uint8_t*>(bytes);
    for (size_t i = 0; i < length; ++i) {
        buffer_[length_++ % 64] = data[i];
        if (length_ % 64 == 0) block(buffer_);
    }
}

void Sha256::finish(Digest& digest) {
    const uint64_t bits = length_ * 8;
    const uint8_t mark = 0x80;
    const uint8_t zero = 0;
    add(&mark, 1);
    while (length_ % 64 != 56) add(&zero, 1);
    for (int shift = 56; shift >= 0; shift -= 8) {
        const auto byte = static_cast<uint8_t>(bits >> shift);
        add(&byte, 1);
    }
    for (int i = 0; i < 32; ++i) digest[i] = static_cast<uint8_t>(state_[i / 4] >> (24 - 8 * (i % 4)));
}

void hmac_sha256(const Digest& key, std::string_view message, Digest& digest) {
    uint8_t pad[64];
    const auto fill = [&](uint8_t mask) {
        for (size_t i = 0; i < sizeof pad; ++i) pad[i] = static_cast<uint8_t>((i < sizeof key ? key[i] : 0) ^ mask);
    };
    Sha256 inner;
    fill(0x36);
    inner.add(pad, sizeof pad);
    inner.add(message);
    inner.finish(digest);
    Sha256 outer;
    fill(0x5c);
    outer.add(pad, sizeof pad);
    outer.add(digest, sizeof digest);
    outer.finish(digest);
}

void Sessions::begin(std::string_view username, std::string_view password, const Digest& secret) {
    on_ = !username.empty();
    digest_username(username, username_);
    digest_password(password, password_);
    uint8_t login[2 * sizeof(Digest)];
    std::memcpy(login, username_, sizeof username_);
    std::memcpy(login + sizeof username_, password_, sizeof password_);
    hmac_sha256(secret, {reinterpret_cast<const char*>(login), sizeof login}, key_);
}

bool Sessions::credentials_match(std::string_view username, std::string_view password) const {
    Digest digest;
    digest_username(username, digest);
    const bool username_ok = same_bytes(digest, username_, sizeof digest);
    digest_password(password, digest);
    const bool password_ok = same_bytes(digest, password_, sizeof digest);
    return username_ok && password_ok;
}

CookieText Sessions::cookie(bool remember, Time now) const {
    const int lifetime = remember ? kRememberSeconds : kSessionSeconds;
    char expires[24];
    std::snprintf(expires, sizeof expires, "%lld", static_cast<long long>(now + lifetime));
    char signature[kSignatureLength];
    sign(key_, expires, signature);
    char age[24] = "";
    if (remember) std::snprintf(age, sizeof age, "; Max-Age=%d", lifetime);
    char text[160];
    std::snprintf(text, sizeof text, "%s=%s.%.*s; Path=/; HttpOnly; SameSite=Lax%s", kCookieName.data(), expires,
                  static_cast<int>(sizeof signature), signature, age);
    return CookieText(text);
}

bool Sessions::signed_in(std::string_view cookie_header, Time now) const {
    if (!on_) return true;
    while (!cookie_header.empty()) {
        const std::string_view part = cookie_header.substr(0, cookie_header.find(';'));
        cookie_header.remove_prefix(part.size() < cookie_header.size() ? part.size() + 1 : part.size());
        const size_t equals = part.find('=');
        if (equals != std::string_view::npos && trimmed(part.substr(0, equals)) == kCookieName &&
            valid(trimmed(part.substr(equals + 1)), now)) {
            return true;
        }
    }
    return false;
}

bool Sessions::valid(std::string_view token, Time now) const {
    const size_t dot = token.find('.');
    if (dot == 0 || dot > 12 || token.size() != dot + 1 + kSignatureLength) return false;
    const std::string_view digits = token.substr(0, dot);
    Time expires = 0;
    for (char c : digits) {
        if (c < '0' || c > '9') return false;
        expires = expires * 10 + (c - '0');
    }
    char signature[kSignatureLength];
    sign(key_, digits, signature);
    return same_bytes(token.data() + dot + 1, signature, sizeof signature) && now < expires &&
           expires <= now + kRememberSeconds;
}

Throttle::Entry* Throttle::find(std::string_view address) {
    for (Entry& entry : entries_) {
        if (entry.failures > 0 && entry.address.view() == address) return &entry;
    }
    return nullptr;
}

int Throttle::wait_seconds(std::string_view address, uint64_t uptime_ms) {
    const Entry* entry = find(address);
    if (!entry || entry->failures < kMaxFailures) return 0;
    const uint64_t until = entry->last_ms + kLockoutMs;
    return until <= uptime_ms ? 0 : static_cast<int>((until - uptime_ms + 999) / 1000);
}

void Throttle::failed(std::string_view address, uint64_t uptime_ms) {
    Entry* entry = find(address);
    if (!entry) {
        entry = std::min_element(std::begin(entries_), std::end(entries_),
                                 [](const Entry& a, const Entry& b) { return a.last_ms < b.last_ms; });
        *entry = {};
        entry->address.assign(address);
    }
    if (uptime_ms - entry->last_ms > kLockoutMs) entry->failures = 0;
    entry->failures = static_cast<uint8_t>(std::min(entry->failures + 1, kMaxFailures));
    entry->last_ms = uptime_ms;
}

void Throttle::succeeded(std::string_view address) {
    if (Entry* entry = find(address)) *entry = {};
}

Text<80> wait_message(int seconds) {
    const int minutes = seconds <= 60 ? 1 : (seconds + 59) / 60;
    char text[80];
    std::snprintf(text, sizeof text, "Too many wrong tries. Try again in %d minute%s.", minutes,
                  minutes == 1 ? "" : "s");
    return Text<80>(text);
}

void write_signin_page(Out& out, std::string_view error, std::string_view username, bool remember) {
    out.put(R"(<!doctype html><html lang="en"><head><meta charset="utf-8">)"
            R"(<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">)"
            R"(<meta name="color-scheme" content="light dark">)"
            R"(<meta name="apple-mobile-web-app-capable" content="yes">)"
            R"(<meta name="apple-mobile-web-app-title" content="Solar">)"
            R"(<title>Sign in - Solar</title>)"
            R"(<link rel="icon" href="/static/icon.svg" type="image/svg+xml">)"
            R"(<link rel="apple-touch-icon" sizes="180x180" href="/static/apple-touch-icon.png">)"
            R"(<link rel="stylesheet" href="/static/style.css">)"
            R"(</head><body class="signin-body"><main class="signin">)"
            R"(<form class="card signin-card" method="post" action="/login"><div class="signin-brand">)"
            R"(<svg class="brand-mark" viewBox="0 0 40 40" aria-hidden="true" focusable="false">)"
            R"(<circle class="bm-sun" cx="27" cy="12" r="6"/>)"
            R"(<path class="bm-rays" d="M27 2.5v2M27 19.5v2M17.5 12h2M34.5 12h2M20.3 5.3l1.4 1.4M32.3 17.3l1.4 1.4)"
            R"(M20.3 18.7l1.4-1.4M32.3 6.7l1.4-1.4"/>)"
            R"(<path class="bm-roof" d="M4 23.5 15 14l11 9.5"/>)"
            R"(<path class="bm-house" d="M7 21.5V35h16V21.5"/>)"
            R"(<path class="bm-door" d="M13 35v-6h4v6"/>)"
            R"(</svg><h1>Solar dashboard</h1></div>)"
            R"(<p class="signin-intro">Sign in to see the solar system.</p>)");
    if (!error.empty()) {
        out.put(R"(<p class="signin-error" role="alert">)");
        out.put_html(error);
        out.put("</p>");
    }
    out.put(R"(<label class="signin-label" for="username">Username</label>)"
            R"(<input class="signin-input" id="username" name="username" type="text" autocomplete="username" )"
            R"(autocapitalize="none" autocorrect="off" spellcheck="false" required)");
    if (username.empty()) out.put(" autofocus");
    out.put(R"( value=")");
    out.put_html(username);
    out.put(R"("><label class="signin-label" for="password">Password</label>)"
            R"(<input class="signin-input" id="password" name="password" type="password" )"
            R"(autocomplete="current-password" required)");
    if (!username.empty()) out.put(" autofocus");
    out.put(R"(><label class="signin-remember"><input type="checkbox" name="remember" value="1")");
    if (remember) out.put(" checked");
    out.put(R"(><span>Stay signed in for a week</span></label>)"
            R"(<button class="btn signin-button" type="submit">Sign in</button></form></main></body></html>)");
}

}
