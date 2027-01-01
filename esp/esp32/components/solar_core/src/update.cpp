#include "solar/update.hpp"

#include <algorithm>

#include "text.hpp"

namespace solar {
namespace {

constexpr char kOffline[] = "Could not reach GitHub. Check the internet connection, then try again.";
constexpr char kFailed[] = "The update did not work, so nothing changed.";
constexpr char kTestFailed[] = "The new version failed its test, so nothing changed.";
constexpr char kNeedsCable[] = "This version needs the USB cable.";
constexpr std::string_view kTag = "/tag/v";
constexpr uint64_t kProofMs = 120'000;
/// The page waits 5 minutes for the board to come back.
constexpr uint64_t kProofLimitMs = 240'000;

/// The numbers of a release like "1.2.3" as one, to compare; 0 for any other text.
int version_number(std::string_view text) {
    int version = 0;
    for (int part = 0; part < 3; ++part) {
        const std::optional<int> number = parse_digits(take_part(text, '.'));
        if (!number || *number > 999) return 0;
        version = version * 1000 + *number;
    }
    return text.empty() ? version : 0;
}

/// Takes the file that is flashed over USB: the program in it goes to the other slot. Its partition table must be the
/// one in use, because an update can't change that.
class ReleaseFile final : public BodySink {
   public:
    ReleaseFile(Slots& slots, const Text<16>& version)
        : slots_(slots), version_(version.c_str(), version.view().size() + 1) {}

    bool on_body(std::string_view piece) override {
        other_table_ = !agrees(piece, kTableAt, slots_.table());
        if (other_table_ || !agrees(piece, kVersionAt, version_)) return false;
        const size_t before_program = at_ < kProgramAt ? std::min(piece.size(), kProgramAt - at_) : 0;
        at_ += piece.size();
        piece.remove_prefix(before_program);
        return piece.empty() || slots_.write(piece);
    }
    bool has_other_table() const { return other_table_; }
    bool has_version() const { return at_ >= kVersionAt + version_.size(); }

   private:
    static constexpr size_t kTableAt = 0x8000;
    static constexpr size_t kProgramAt = 0x10000;
    static constexpr size_t kVersionAt = kProgramAt + 0x30;

    /// Whether `piece` has nothing else where the file must have `expected`, from `start` on.
    bool agrees(std::string_view piece, size_t start, std::string_view expected) const {
        const size_t from = std::max(at_, start);
        const size_t to = std::min(at_ + piece.size(), start + expected.size());
        return from >= to || piece.substr(from - at_, to - from) == expected.substr(from - start, to - from);
    }

    Slots& slots_;
    /// With the zero byte that ends it in the file.
    const std::string_view version_;
    size_t at_ = 0;
    bool other_table_ = false;
};

/// One request on the way to an address that redirects may lead to.
class Hop final : public WebSink {
   public:
    Hop(Url& url, BodySink* body) : url_(url), body_(body) {}

    void on_header(std::string_view name, std::string_view value) override {
        if (same_ignoring_case(name, "Location")) moved_ = starts_with(value, "https://") && url_.assign(value);
    }
    bool on_body(std::string_view piece) override { return !moved_ && body_ && body_->on_body(piece); }
    bool moved() const { return moved_; }

   private:
    Url& url_;
    BodySink* const body_;
    bool moved_ = false;
};

}

bool Updater::accept(std::string_view version) {
    const Guard guard(lock_);
    if (state_.step != Step::kNone) return true;
    if (version != state_.latest.view() || !is_newer(version)) return false;
    state_ = {state_.latest, Step::kDownload, nullptr, false};
    return true;
}

bool Updater::is_running() const { return state().step != Step::kNone; }

void Updater::write_status(Json& json) const {
    constexpr std::string_view kSteps[] = {"", "download", "test", "restart"};
    const auto text_or_null = [&json](const char* name, std::string_view text) {
        json.key(name);
        text.empty() ? json.null() : json.string(text);
    };
    State now = state();
    const bool on_trial = slots_.on_trial();
    if (on_trial) {
        now.latest.assign(firmware_.version);
        now.step = Step::kRestart;
    }
    Text<160> notes;
    if (!now.latest.empty()) {
        for (const std::string_view part : {firmware_.home, std::string_view("/releases"), kTag, now.latest.view()}) {
            notes.append(part);
        }
    }
    json.begin_object();
    json.key("version").string(firmware_.version);
    text_or_null("latest", now.latest.view());
    json.key("available").boolean(is_newer(now.latest.view()));
    text_or_null("step", kSteps[static_cast<int>(now.step)]);
    text_or_null("problem", now.problem ? now.problem : "");
    json.key("by_hand").boolean(now.by_hand);
    text_or_null("notes", notes.view());
    json.key("last");
    const std::string_view other = slots_.other_version();
    const bool failed = slots_.other_failed();
    if (!on_trial && version_number(other) && (failed || version_number(other) < version_number(firmware_.version))) {
        json.begin_object();
        json.key("from").string(failed ? firmware_.version : other);
        json.key("to").string(failed ? other : firmware_.version);
        json.key("ok").boolean(!failed);
        json.end_object();
    } else {
        json.null();
    }
    json.end_object();
}

void Updater::check() {
    if (is_running()) return;
    url_.assign(firmware_.home);
    url_.append("/releases/latest");
    const bool found = get(kCheckMs, nullptr).status == 200;
    const size_t tag = url_.view().rfind(kTag);
    const std::string_view newest = found && tag != std::string_view::npos ? url_.view().substr(tag + kTag.size()) : "";
    if (!version_number(newest)) return stop(kOffline);
    const Guard guard(lock_);
    state_.latest.assign(newest);
    state_.problem = nullptr;
    state_.by_hand = false;
}

void Updater::run() {
    const State accepted = state();
    if (accepted.step != Step::kDownload) return;
    url_.assign(firmware_.home);
    for (const std::string_view part : {std::string_view("/releases/download/v"), accepted.latest.view(),
                                        std::string_view("/solar-monitor-"), firmware_.chip, std::string_view(".bin")}) {
        url_.append(part);
    }
    ReleaseFile file(slots_, accepted.latest);
    if (!slots_.begin()) return stop(kFailed);
    const WebReply reply = get(kDownloadMs, &file);
    if (reply.status == 200 && file.has_other_table()) return stop(kNeedsCable, true);
    if (reply.status != 200 || reply.outcome != Outcome::kOk || !file.has_version()) return stop(kFailed);
    enter(Step::kTest);
    if (!slots_.finish()) return stop(kTestFailed);
    enter(Step::kRestart);
    slots_.restart();
}

Updater::State Updater::state() const {
    const Guard guard(lock_);
    return state_;
}

bool Updater::is_newer(std::string_view version) const {
    return version_number(version) > version_number(firmware_.version);
}

WebReply Updater::get(uint32_t total_ms, BodySink* body) {
    const uint64_t end_ms = clock_.uptime_ms() + total_ms;
    for (int redirects = 0;; ++redirects) {
        const uint64_t left_ms = end_ms - std::min(end_ms, clock_.uptime_ms());
        Hop hop(url_, body);
        const WebReply reply = internet_.ask({url_.view(), "", std::nullopt, static_cast<uint32_t>(left_ms)}, hop);
        if (!hop.moved() || redirects == kMaxRedirects) return reply;
    }
}

void Updater::enter(Step step) {
    const Guard guard(lock_);
    state_.step = step;
}

void Updater::stop(const char* problem, bool by_hand) {
    slots_.abort();
    const Guard guard(lock_);
    state_ = {state_.latest, Step::kNone, problem, by_hand};
}

Proof judge(uint64_t uptime_ms, bool works) {
    if (works && uptime_ms >= kProofMs) return Proof::kPassed;
    return uptime_ms < kProofLimitMs ? Proof::kWait : Proof::kFailed;
}

}
