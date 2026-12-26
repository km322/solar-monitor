#include "solar/pvs_client.hpp"

#include <cstdarg>
#include <cstdio>

namespace solar {
namespace {

constexpr int kHttpOk = 200;
constexpr int kHttpNothingFound = 400;
constexpr int kHttpUnauthorized = 401;
constexpr std::string_view kUser = "ssm_owner:";
constexpr size_t kCredentialBytes = kUser.size() + kPasswordLength;
static_assert(kCredentialBytes % 3 == 0, "so that base64 needs no padding");

class VarsBody final : public BodySink {
   public:
    explicit VarsBody(VarSink& sink) : parser_(sink) {}
    bool on_body(std::string_view piece) override { return parser_.feed(piece); }
    bool complete() const { return parser_.finish(); }
    int found() const { return parser_.found(); }

   private:
    VarsParser parser_;
};

class IdentitySink final : public VarSink {
   public:
    explicit IdentitySink(Identity& identity) : identity_(identity) {}
    void on_var(std::string_view name, std::string_view value) override { file_identity(identity_, name, value); }

   private:
    Identity& identity_;
};

class LoginBody final : public BodySink {
   public:
    bool on_body(std::string_view piece) override {
        length_ += piece.copy(text_ + length_, sizeof text_ - length_);
        return true;
    }

    std::string_view session() const {
        std::string_view rest(text_, length_);
        for (std::string_view mark : {"\"session\"", ":", "\""}) {
            const size_t at = rest.find(mark);
            if (at == rest.npos) return {};
            rest.remove_prefix(at + mark.size());
        }
        const size_t end = rest.find('"');
        return end == rest.npos ? std::string_view() : rest.substr(0, end);
    }

   private:
    char text_[256];
    size_t length_ = 0;
};

bool fits_in_cookie(std::string_view session) {
    if (session.empty() || session.size() >= sizeof Reply::session) return false;
    for (char c : session) {
        if (c <= ' ' || c > '~' || c == ';') return false;
    }
    return true;
}

Text<64> login_header(const Serial& serial) {
    constexpr char kAlphabet[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    char credentials[kCredentialBytes];
    kUser.copy(credentials, kUser.size());
    const std::string_view text = serial.view();
    for (size_t i = 0; i < kPasswordLength; ++i) {
        const char c = text[text.size() - kPasswordLength + i];
        credentials[kUser.size() + i] = c >= 'a' && c <= 'z' ? static_cast<char>(c - 32) : c;
    }
    char encoded[kCredentialBytes / 3 * 4 + 1] = "";
    char* out = encoded;
    for (size_t i = 0; i < kCredentialBytes; i += 3) {
        const uint32_t bits = static_cast<uint8_t>(credentials[i]) << 16 |
                              static_cast<uint8_t>(credentials[i + 1]) << 8 | static_cast<uint8_t>(credentials[i + 2]);
        for (int shift = 18; shift >= 0; shift -= 6) *out++ = kAlphabet[bits >> shift & 63];
    }
    char header[64];
    std::snprintf(header, sizeof header, "Authorization: basic %s\r\n", encoded);
    return Text<64>(header);
}

}

void PvsClient::use(const Host& host, const Serial& serial) {
    host_ = host;
    serial_ = serial;
    forget_session();
}

void PvsClient::forget_session() { session_[0] = '\0'; }

PvsResult PvsClient::read_identity(Identity& identity) {
    identity = {};
    IdentitySink sink(identity);
    VarsBody body(sink);
    if (!request(kIdentityPath, "", body)) return failure_;
    if (reply_.status == kHttpNothingFound) return fail(PvsResult::kNothingFound, "PVSNoData: variable not available");
    if (reply_.status != kHttpOk) return fail_status();
    if (!body.complete()) return fail(PvsResult::kHttpError, "PVSHTTPError: unreadable reply");
    return PvsResult::kOk;
}

PvsResult PvsClient::login() {
    forget_session();
    if (serial_.view().size() < kPasswordLength) {
        return fail(PvsResult::kLoginRefused, "PVSAuthError: PVS serial must be at least 5 characters long");
    }
    Identity identity;
    if (const PvsResult result = read_identity(identity); result != PvsResult::kOk) return result;
    if (!serial_matches(identity.serial.view(), serial_.view())) {
        return fail(PvsResult::kWrongDevice,
                    "PVSIdentityError: the device at %s is not the configured PVS; not sending the password",
                    host_.c_str());
    }
    LoginBody body;
    if (!request(kLoginPath, login_header(serial_).c_str(), body)) return failure_;
    if (reply_.status == kHttpUnauthorized) {
        return fail(PvsResult::kLoginRefused, "PVSAuthError: the PVS rejected the login (check the serial number)");
    }
    if (reply_.status != kHttpOk) {
        return fail(PvsResult::kHttpError, "PVSHTTPError: login failed with HTTP %d", reply_.status);
    }
    const std::string_view session = reply_.session[0] ? std::string_view(reply_.session) : body.session();
    if (!fits_in_cookie(session)) return fail(PvsResult::kHttpError, "PVSHTTPError: login reply had no session");
    session_[session.copy(session_, sizeof session_ - 1)] = '\0';
    session_since_ms_ = clock_.uptime_ms();
    verified_ms_.reset();
    return PvsResult::kOk;
}

PvsResult PvsClient::read(const char* path, VarSink& sink, void (*retry)(void* context), void* context) {
    found_ = 0;
    const bool fresh = !session_[0] || clock_.uptime_ms() - session_since_ms_ > kSessionRefreshMs;
    if (fresh) {
        if (const PvsResult result = login(); result != PvsResult::kOk) return result;
    }
    const Attempt first = attempt(path, sink);
    const bool trusted = fresh || (verified_ms_ && clock_.uptime_ms() - *verified_ms_ <= kSessionTrustMs);
    if (first == Attempt::kFailed) return failure_;
    if (first == Attempt::kOk || (first == Attempt::kEmpty && trusted)) return PvsResult::kOk;

    if (const PvsResult result = login(); result != PvsResult::kOk) return result;
    retry(context);
    switch (attempt(path, sink)) {
        case Attempt::kOk:
        case Attempt::kEmpty: return PvsResult::kOk;
        case Attempt::kFailed: return failure_;
        case Attempt::kEnded: break;
    }
    return fail_status();
}

PvsClient::Attempt PvsClient::attempt(const char* path, VarSink& sink) {
    char header[sizeof session_ + 24];
    std::snprintf(header, sizeof header, "Cookie: session=%s\r\n", session_);
    VarsBody body(sink);
    if (!request(path, header, body)) return Attempt::kFailed;
    switch (reply_.status) {
        case kHttpOk: break;
        case kHttpNothingFound: return Attempt::kEmpty;
        case kHttpUnauthorized:
        case 403:
        case 500: return Attempt::kEnded;
        default: fail_status(); return Attempt::kFailed;
    }
    if (!body.complete()) return Attempt::kEnded;
    found_ = body.found();
    if (found_ == 0) return Attempt::kEmpty;
    verified_ms_ = clock_.uptime_ms();
    return Attempt::kOk;
}

bool PvsClient::request(const char* path, const char* header, BodySink& body) {
    if (host_.empty()) {
        fail(PvsResult::kUnreachable, "PVSError: no PVS address known yet");
        return false;
    }
    reply_ = transport_.get(host_, path, header, step_ms_, body);
    switch (reply_.outcome) {
        case Reply::Outcome::kOk:
        case Reply::Outcome::kStopped: return true;
        case Reply::Outcome::kTlsFailed:
            fail(PvsResult::kUnreachable, "PVSUnreachable: secure connection to %s failed", host_.c_str());
            break;
        case Reply::Outcome::kTooSlow:
            fail(PvsResult::kUnreachable, "PVSUnreachable: the reply from %s took too long", host_.c_str());
            break;
        case Reply::Outcome::kBadReply: fail(PvsResult::kHttpError, "PVSHTTPError: unreadable reply"); break;
        case Reply::Outcome::kUnreachable:
            fail(PvsResult::kUnreachable, "PVSUnreachable: could not talk to the PVS at %s", host_.c_str());
            break;
    }
    return false;
}

PvsResult PvsClient::fail(PvsResult result, const char* format, ...) {
    char text[160];
    va_list arguments;
    va_start(arguments, format);
    std::vsnprintf(text, sizeof text, format, arguments);
    va_end(arguments);
    error_.assign(text);
    failure_ = result;
    return result;
}

PvsResult PvsClient::fail_status() {
    if (reply_.status == kHttpOk) return fail(PvsResult::kHttpError, "PVSHTTPError: unreadable reply");
    return fail(PvsResult::kHttpError, "PVSHTTPError: PVS returned HTTP %d", reply_.status);
}

bool find_pvs(Transport& transport, const Clock& clock, Scanner& scanner, const Serial& serial, Host& found,
              Host& other) {
    PvsClient client(transport, clock);
    client.set_step_ms(PvsClient::kLiveStepMs);
    other = {};
    Host address;
    for (bool more = scanner.next(true, address); more; more = scanner.next(false, address)) {
        client.use(address, serial);
        Identity identity;
        if (client.read_identity(identity) != PvsResult::kOk || !identity.is_pvs()) continue;
        if (serial_matches(identity.serial.view(), serial.view())) {
            found = address;
            return true;
        }
        other = address;
    }
    return false;
}

}
