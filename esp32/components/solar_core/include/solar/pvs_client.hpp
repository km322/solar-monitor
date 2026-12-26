#pragma once

#include <optional>
#include <string_view>

#include "solar/pvs.hpp"

namespace solar {

class Clock {
   public:
    /// Means nothing before is_set().
    virtual Time now() const = 0;
    virtual bool is_set() const = 0;
    /// Never jumps.
    virtual uint64_t uptime_ms() const = 0;
    /// Since internet time last came; nothing if it hasn't since the start.
    virtual std::optional<uint64_t> internet_age_ms() const = 0;
    /// When the firmware was made: no real time is earlier.
    virtual Time built() const = 0;
    virtual void set(Time time) = 0;

   protected:
    ~Clock() = default;
};

class BodySink {
   public:
    /// Takes the next piece, of any size. False stops the request.
    virtual bool on_body(std::string_view piece) = 0;

   protected:
    ~BodySink() = default;
};

struct Reply {
    enum class Outcome : uint8_t { kOk, kUnreachable, kTlsFailed, kTooSlow, kBadReply, kStopped };
    Outcome outcome = Outcome::kUnreachable;
    int status = 0;
    /// The "session" cookie, or "".
    char session[100] = "";
};

class Transport {
   public:
    /// One HTTPS GET. A path that request_allowed() refuses ends in kStopped before a connection is opened. `header` is
    /// a whole line ending in "\r\n", or "". Each network step may take `step_ms`, and all of it twice that.
    virtual Reply get(const Host& host, const char* path, const char* header, uint32_t step_ms, BodySink& body) = 0;

   protected:
    ~Transport() = default;
};

enum class PvsResult : uint8_t {
    kOk,
    kUnreachable,
    kLoginRefused,
    /// Another serial answers at the address; the password was not sent.
    kWrongDevice,
    /// An unexpected status or an unreadable reply.
    kHttpError,
    /// The PVS answered, but without what every PVS has.
    kNothingFound,
};

/// The one client for everything that asks the PVS, so there is one login and never more than one connection.
class PvsClient {
   public:
    static constexpr uint32_t kPollStepMs = 15'000;
    static constexpr uint32_t kLiveStepMs = 5'000;
    static constexpr uint32_t kSessionRefreshMs = 240'000;
    static constexpr uint32_t kSessionTrustMs = 30'000;

    PvsClient(Transport& transport, const Clock& clock) : transport_(transport), clock_(clock) {}

    /// `serial` is the full serial or at least its last 5 characters. Forgets the session.
    void use(const Host& host, const Serial& serial);
    const Host& host() const { return host_; }
    void set_step_ms(uint32_t step_ms) { step_ms_ = step_ms; }
    void forget_session();

    /// Needs no login.
    PvsResult read_identity(Identity& identity);
    /// Sends the password only right after the device at the address reported the configured serial.
    PvsResult login();

    /// Asks for `path`, after a login if there is no session, and a second time after a login when the session seems to
    /// have ended: 401, 403, 500, an unreadable reply, or an empty one if the session has not worked lately. `retry` runs
    /// before that, to clear what was filed. HTTP 400 says that nothing matches: kOk, and found() is 0.
    PvsResult read(const char* path, VarSink& sink, void (*retry)(void* context), void* context);
    int found() const { return found_; }

    /// What went wrong, in the Python app's words: "PVSUnreachable: ...".
    const char* error() const { return error_.c_str(); }
    /// Of the last request.
    Reply::Outcome outcome() const { return reply_.outcome; }
    int status() const { return reply_.status; }

   private:
    enum class Attempt : uint8_t { kOk, kEmpty, kEnded, kFailed };

    Attempt attempt(const char* path, VarSink& sink);
    bool request(const char* path, const char* header, BodySink& body);
    PvsResult fail(PvsResult result, const char* format, ...) __attribute__((format(printf, 3, 4)));
    PvsResult fail_status();

    Transport& transport_;
    const Clock& clock_;
    Host host_;
    Serial serial_;
    uint32_t step_ms_ = kPollStepMs;
    int found_ = 0;
    uint64_t session_since_ms_ = 0;
    std::optional<uint64_t> verified_ms_;
    char session_[sizeof Reply::session] = "";
    Reply reply_;
    PvsResult failure_ = PvsResult::kOk;
    Text<160> error_;
};

class Scanner {
   public:
    /// The next address of the home network that accepts connections on port 443, in any order; false
    /// after the last one. `restart` begins again. At most 1024 addresses around the board's own.
    virtual bool next(bool restart, Host& host) = 0;

   protected:
    ~Scanner() = default;
};

/// Looks for the PVS with this serial, which may take minutes. It asks for identities only and never sends a password.
/// `other` is a PVS with another serial, or empty.
bool find_pvs(Transport& transport, const Clock& clock, Scanner& scanner, const Serial& serial, Host& found,
              Host& other);

}
