#include "solar/web.hpp"

#include <algorithm>

#include "solar/csv.hpp"
#include "solar/pge_view.hpp"
#include "text.hpp"

namespace solar {
namespace {

constexpr std::string_view kStatic = "/static/";
constexpr std::string_view kApi = "/api/";
constexpr std::string_view kPanel = "/api/panels/";
constexpr std::string_view kExport = "/export/";
constexpr std::string_view kPublicFiles[] = {"/static/style.css", "/static/icon.svg", "/static/apple-touch-icon.png"};
constexpr std::string_view kRoof = "/api/roof";
constexpr std::string_view kUpdate = "/api/update";
constexpr std::string_view kFindUpdate = "/api/update/check";
constexpr std::string_view kInstallUpdate = "/api/update/install";
constexpr std::string_view kPge = "/api/pge";
constexpr std::string_view kPgeSync = "/api/pge/sync";
constexpr std::string_view kPgeCode = "/api/pge/mfa";
constexpr std::string_view kPostPaths[] = {"/login",  "/logout", "/api/check", kRoof,
                                           kPgeSync, kPgeCode,  kFindUpdate,  kInstallUpdate};
constexpr std::string_view kNoRoof = R"({"layout": null})";
constexpr size_t kPathBytes = 128;
constexpr char kClockNotSet[] = "the clock is not set yet";

template <size_t N>
bool contains(const std::string_view (&list)[N], std::string_view text) {
    return std::find(std::begin(list), std::end(list), text) != std::end(list);
}

/// What comes after the "?".
std::string_view query_of(const Request& request) {
    const size_t question = request.target.find('?');
    return question == std::string_view::npos ? "" : request.target.substr(question + 1);
}

/// Gives the browser more time for each piece.
class Patient final : public Sink {
   public:
    explicit Patient(Response& response) : response_(response) {}
    bool write(std::string_view piece) override {
        response_.allow_more_time();
        return response_.write(piece);
    }

   private:
    Response& response_;
};

void send_roof(Response& response, std::string_view layout) {
    response.start(200, kJsonType, kNoStore, "");
    response.write(layout);
}

}

Dashboard::Next Dashboard::answer(const Request& request, Response& response) {
    char decoded[kPathBytes];
    size_t length = 0;
    decode_url(request.target.substr(0, request.target.find_first_of("?#")), false, decoded, sizeof decoded, length);
    const std::string_view path(decoded, length);
    if (request.method == Method::kOther || (request.method == Method::kPost && !contains(kPostPaths, path))) {
        send_json_error(response, 501, "unsupported method");
    } else if (!allowed_host(request.host)) {
        send_misdirected(response, path);
    } else if (request.method == Method::kPost) {
        return answer_post(request, path, response);
    } else {
        answer_get(request, path, response);
    }
    return Next::kDone;
}

void Dashboard::answer_get(const Request& request, std::string_view path, Response& response) {
    if (path == "/login") {
        if (signed_in(request)) return redirect(response, "/");
        return send_signin_page(response, 200, "", "", false);
    }
    if (!signed_in(request) && !contains(kPublicFiles, path)) {
        if (!starts_with(path, kApi)) return redirect(response, "/login");
        if (!clock_.is_set()) return send_json_error(response, 503, kClockNotSet);
        return send_json_error(response, 401, "sign in required");
    }
    if (path == "/" || path == "/index.html" || path == "/static/index.html") {
        response.send_file(sessions_.on() ? "index.html (signed in)" : "index.html");
    } else if (starts_with(path, kStatic)) {
        if (!response.send_file(path.substr(kStatic.size()))) send_json_error(response, 404, "not found");
    } else if (path == kRoof) {
        const std::string_view saved = roof_.load();
        send_roof(response, check_roof(saved) == Roof::kLayout ? saved : kNoRoof);
    } else if (path == "/api/timelapse") {
        send_timelapse(request, response);
    } else if (starts_with(path, kApi)) {
        answer_api(request, path, response);
    } else if (starts_with(path, kExport)) {
        send_csv(response, path.substr(kExport.size()));
    } else {
        send_json_error(response, 404, "not found");
    }
}

Dashboard::Next Dashboard::answer_post(const Request& request, std::string_view path, Response& response) {
    if (!same_origin(request)) {
        send_json_error(response, 403, "refused: the request came from another website");
    } else if (path == "/logout") {
        redirect(response, sessions_.on() ? "/login" : "/", kClearCookie);
    } else if (path != "/login" && !signed_in(request)) {
        send_json_error(response, 401, "sign in required");
    } else if (request.body_too_large || (path != kRoof && request.body.size() > kMaxFormBytes)) {
        send_json_error(response, 413, "that file is too large");
    } else if (path == "/api/check") {
        return Next::kRunCheck;
    } else if (path == kFindUpdate) {
        if (!updater_.is_running()) return Next::kFindUpdate;
        send_update(response);
    } else if (path == kInstallUpdate) {
        install_update(request, response);
    } else if (path == kRoof) {
        save_roof(request, response);
    } else if (path == kPgeSync || path == kPgeCode) {
        step_pge(request, path, response);
    } else {
        sign_in(request, response);
    }
    return Next::kDone;
}

void Dashboard::answer_api(const Request& request, std::string_view path, Response& response) {
    const auto begin = [&] { response.start(200, kJsonType, kNoStore, ""); };
    Out out(response);
    Json json(out);
    if (path == "/api/session") {
        begin();
        json.begin_object();
        json.key("check").boolean(true);
        json.key("pge").boolean(settings_.pge);
        json.key("live").boolean(true);
        json.key("update").boolean(true);
        json.key("settings").boolean(false);
        json.key("version").string(settings_.version);
        json.end_object();
        out.finish();
        return;
    }
    if (path == kUpdate) return send_update(response);
    const bool is_panel = starts_with(path, kPanel);
    const bool is_history = path == "/api/history";
    const bool is_now = path == "/api/now";
    const bool is_pge = settings_.pge && path == kPge;
    if (!is_panel && !is_history && !is_now && !is_pge && path != "/api/live" && path != "/api/panels") {
        return send_json_error(response, 404, "not found");
    }
    if (!clock_.is_set()) return send_json_error(response, 503, kClockNotSet);

    const Guard guard(lock_);
    ApiContext context = this->context(path == "/api/panels" ? roof_.load() : "");
    if (settings_.pge && (is_now || is_pge)) {
        PgeHours& hours = scratch_.emplace<PgeHours>();
        settings_.pge->read_hours(hours);
        context.pge_hours = &hours;
    }
    if (is_history) {
        HistoryQuery query;
        const char* error = parse_history_query(query_of(request), context.zone.date(context.now), query);
        if (error) return send_json_error(response, 400, error);
        begin();
        write_history(json, context, query);
    } else if (is_panel) {
        const std::string_view serial = path.substr(kPanel.size());
        int index = 0;
        while (index < history_.panel_count() && history_.panel(index).serial != serial) ++index;
        if (index == history_.panel_count()) return send_json_error(response, 404, "unknown panel");
        begin();
        write_panel(json, context, history_.panel(index));
    } else if (is_now) {
        begin();
        write_now(json, context);
    } else if (is_pge) {
        begin();
        write_pge_report(json, context);
    } else if (path == "/api/live") {
        begin();
        write_live(json, live_.read(context.now, clock_.uptime_ms()));
    } else {
        begin();
        write_panels(json, context);
    }
    out.finish();
}

void Dashboard::install_update(const Request& request, Response& response) {
    Text<16> version;
    read_field(request.body, "version", version);
    if (updater_.accept(version.view())) return send_update(response);
    send_json_error(response, 409, "That is no longer the newest version. Check again.");
}

void Dashboard::send_update(Response& response) const {
    response.start(200, kJsonType, kNoStore, "");
    Out out(response);
    Json json(out);
    updater_.write_status(json);
    out.finish();
}

void Dashboard::sign_in(const Request& request, Response& response) {
    if (!sessions_.on()) return redirect(response, "/");
    Text<64> username, password;
    Text<2> remember_text;
    const bool readable = read_field(request.body, "username", username) == Field::kRead &&
                          read_field(request.body, "password", password) == Field::kRead;
    read_field(request.body, "remember", remember_text);
    const bool remember = remember_text.view() == "1";
    const uint64_t now = clock_.uptime_ms();
    if (const int wait = throttle_.wait_seconds(request.client, now)) {
        return send_signin_page(response, 429, wait_message(wait).view(), username.view(), remember);
    }
    if (readable && sessions_.credentials_match(username.view(), password.view())) {
        throttle_.succeeded(request.client);
        return redirect(response, "/", sessions_.cookie(remember, clock_.now()).view());
    }
    throttle_.failed(request.client, now);
    Text<128> error("Wrong username or password.");
    const int wait = throttle_.wait_seconds(request.client, now);
    if (wait) {
        error.append(" ");
        error.append(wait_message(wait).view());
    }
    send_signin_page(response, wait ? 429 : 200, error.view(), username.view(), remember);
}

void Dashboard::save_roof(const Request& request, Response& response) {
    const std::string_view type = request.content_type.substr(0, request.content_type.find(';'));
    if (!same_ignoring_case(trimmed(type), kJsonType)) {
        return send_json_error(response, 415, "the content type must be application/json");
    }
    const Roof roof = check_roof(request.body);
    if (roof == Roof::kInvalid) return send_json_error(response, 400, "that is not a valid roof layout");
    const bool has_layout = roof == Roof::kLayout;
    if (!roof_.save(has_layout ? request.body : "")) return send_json_error(response, 500, "internal error");
    send_roof(response, has_layout ? request.body : kNoRoof);
}

void Dashboard::step_pge(const Request& request, std::string_view path, Response& response) {
    if (!settings_.pge) return send_json_error(response, 404, "not found");
    if (!clock_.is_set()) return send_json_error(response, 503, kClockNotSet);
    Text<16> option;
    Text<64> code;
    const bool has_option = read_field(request.body, "option", option) != Field::kMissing;
    const bool has_code = read_field(request.body, "code", code) != Field::kMissing;
    PgeSync::Answer answer;
    {
        const Guard guard(lock_);
        if (path == kPgeSync) {
            settings_.pge->pull();
        } else if (has_option == has_code) {
            answer = {400, "send either option or code"};
        } else {
            answer = has_option ? settings_.pge->choose(option.view()) : settings_.pge->submit(code.view());
        }
    }
    if (answer.error) return send_json_error(response, answer.status, answer.error);
    answer_api(request, kPge, response);
}

void Dashboard::send_signin_page(Response& response, int status, std::string_view error, std::string_view username,
                                 bool remember) const {
    response.start(status, kHtmlType, kNoStore, "");
    Out out(response);
    write_signin_page(out, error, username, remember);
    out.finish();
}

void Dashboard::send_csv(Response& response, std::string_view name) const {
    CsvExport::Kind kind;
    if (!CsvExport::parse_name(name, kind)) return send_json_error(response, 404, "not found");
    Text<80> headers("Content-Disposition: attachment; filename=\"solar-");
    headers.append(name);
    headers.append("\"\r\n");
    response.start(200, "text/csv; charset=utf-8", kNoStore, headers.view());
    Out out(response);
    CsvExport csv(history_, *settings_.zone, kind);
    csv.write_header(out);
    bool more = true;
    while (more && !out.failed()) {
        response.allow_more_time();
        const Guard guard(lock_);
        more = csv.write_day(out);
    }
    out.finish();
}

void Dashboard::send_timelapse(const Request& request, Response& response) {
    if (!clock_.is_set()) return send_json_error(response, 503, kClockNotSet);
    const ApiContext context = this->context(roof_.load());
    Date date;
    const char* error = parse_date(query_of(request), context.zone.date(context.now), date);
    if (error) return send_json_error(response, 400, error);
    response.start(200, kJsonType, kNoStore, "");
    Out out(response);
    Json json(out);
    Timelapse timelapse(context, date, scratch_.emplace<Replay>().panels);
    bool from_card = settings_.card && settings_.card->has_replay(date);
    json.begin_object();
    {
        const Guard guard(lock_);
        from_card = from_card && !timelapse.is_whole();
        timelapse.write_dates(json);
        from_card ? timelapse.write_scale(json) : timelapse.write_day(json);
    }
    if (from_card) {
        out.put(", ");
        out.finish();
        Patient patient(response);
        settings_.card->send_replay(date, patient);
        return;
    }
    bool more = true;
    while (more && !out.failed()) {
        response.allow_more_time();
        const Guard guard(lock_);
        more = timelapse.write_next(json);
    }
    {
        const Guard guard(lock_);
        timelapse.write_scale(json);
    }
    json.end_object();
    out.finish();
}

void Dashboard::send_misdirected(Response& response, std::string_view path) const {
    if (starts_with(path, kApi)) return send_json_error(response, 421, "misdirected request");
    response.start(421, kHtmlType, kNoStore, "");
    Out out(response);
    out.put(R"(<!doctype html><html lang="en"><head><meta charset="utf-8">)"
            R"(<meta name="viewport" content="width=device-width, initial-scale=1">)"
            R"(<title>Use the dashboard's address</title></head>)"
            R"(<body style="font: 1.25rem/1.5 system-ui, sans-serif; max-width: 34em; margin: 2em auto; padding: 0 1em">)"
            R"(<h1>Use the dashboard's address</h1>)"
            R"(<p>The solar dashboard does not open with this address. Open <a href=")");
    out.put(settings_.home_url);
    out.put(R"(/">)");
    out.put(settings_.home_url);
    out.put("</a> instead, or use the board's IP address.</p></body></html>");
    out.finish();
}

ApiContext Dashboard::context(std::string_view roof) const {
    return {history_,    *settings_.zone, logger_.status(), settings_.site_name.view(),
            clock_.now(), settings_.card ? &settings_.card->status() : nullptr, roof, settings_.pge};
}

bool Dashboard::signed_in(const Request& request) const {
    return sessions_.signed_in(request.cookies, clock_.now());
}

}
