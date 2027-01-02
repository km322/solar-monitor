#pragma once

#include <cstring>
#include <map>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include "expect.hpp"
#include "solar/pge_sync.hpp"

/// The check's data as the flash keeps it.
class FakePgeStore final : public solar::PgeStore {
   public:
    bool load(Part part, void* data, size_t size) override {
        const std::string& saved = parts[static_cast<int>(part)];
        if (saved.size() != size) return false;
        std::memcpy(data, saved.data(), size);
        return true;
    }
    bool save(Part part, const void* data, size_t size) override {
        if (!works) return false;
        parts[static_cast<int>(part)].assign(static_cast<const char*>(data), size);
        ++writes;
        return true;
    }

    std::string parts[3];
    bool works = true;
    int writes = 0;
};

class FakePgeRoom final : public solar::PgeRoom {
   public:
    FakePgeRoom(solar::Internet& internet, const solar::Clock& clock, const solar::PgeLogin& login)
        : internet_(internet), clock_(clock), login_(login) {}
    solar::PgeClient* open() override { return is_free ? &client.emplace(internet_, clock_, login_) : nullptr; }
    void close() override {
        client.reset();
        if (on_close) on_close();
    }

    std::optional<solar::PgeClient> client;
    bool is_free = true;
    void (*on_close)() = nullptr;

   private:
    solar::Internet& internet_;
    const solar::Clock& clock_;
    const solar::PgeLogin& login_;
};

/// A short form of tools/practice_pge.py, for one account: the same answer to a step every time, until a test changes
/// it.
class FakePge final : public solar::Internet {
   public:
    struct Answer {
        int status = 200;
        std::string body;
        std::vector<std::pair<std::string, std::string>> headers;
        solar::Outcome outcome = solar::Outcome::kOk;
    };
    struct Asked {
        std::string step, url, headers, body;
    };

    static std::string apex(const std::string& returned, const std::string& state = "SUCCESS") {
        return R"({"actions": [{"id": "1;a", "state": ")" + state + R"(", "returnValue": {"returnValue": )" + returned +
               R"(, "cacheable": false}, "error": []}, {"state": "warning"}]})";
    }

    FakePge() {
        answers["login"] = {
            200,
            apex(R"({"retMessage": "https://myaccount.pge.com/frontdoor?sid=s%211"})"),
            {{"Set-Cookie", "BrowserId=b1; domain=.pge.com; path=/"}}};
        answers["frontdoor"] = {302, "", {{"Location", "/myaccount/s/"}, {"Set-Cookie", "sid=s1; path=/; secure"}}};
        answers["home"] = {200, "<html>", {{"Set-Cookie", "__Host-ERIC_PROD-1=aura1; path=/; secure"}}};
        for (const char* name : {"generateToken", "copyToSessionCacheForUser", "setBillingAccountSelection"}) {
            answers[name] = {200, apex(R"({"retMessage": "success"})"), {}};
        }
        answers["token page"] = {200, "<script> let tokenFromApex = 'token1'; </script>", {}};
        answers["getSessionCacheVarLWC"] = {200, apex(R"({"userAccounts": "[{\"value\": \"11\"}]"})"), {}};
        answers["customers"] = {200, customers({{"2222222222", "ELEC", "HOUR"}}), {{"Set-Cookie", "LB=o1; path=/"}}};
        answers["cost"] = {200, R"({"reads": [
            {"startTime": "2026-11-11T00:00:00.000-08:00", "endTime": "2026-11-11T01:00:00.000-08:00", "value": 1.5},
            {"startTime": "2026-11-11T01:00:00.000-08:00", "endTime": "2026-11-11T02:00:00.000-08:00", "value": -0.25},
            {"startTime": "2026-11-11T02:00:00.000-08:00", "endTime": "2026-11-11T03:00:00.000-08:00", "value": 0}]})",
                           {}};
        answers["usage"] = {200, R"({"reads": [
            {"startTime": "2026-11-11T02:00:00.000-08:00", "endTime": "2026-11-11T03:00:00.000-08:00",
             "consumption": {"value": 0, "type": "ACTUAL"}}]})",
                            {}};
        answers["registers"] = {200, R"({"data": null})", {}};
        answers["register reads"] = {200, R"({"data": null})", {}};
    }

    static std::string customers(const std::vector<std::vector<std::string>>& meters) {
        std::string text = R"({"customers": [{"uuid": "c-1", "utilityAccounts": [)";
        for (const auto& meter : meters) {
            text += text.back() == '[' ? "" : ", ";
            text += R"({"uuid": "a-)" + meter[0] + R"(", "preferredUtilityAccountId": ")" + meter[0] +
                    R"(", "meterType": ")" + meter[1] + R"(", "readResolution": ")" + meter[2] + "\"}";
        }
        return text + "]}]}";
    }

    static std::string step_of(const solar::WebRequest& request) {
        const std::string url(request.url);
        const std::string body(request.body.value_or(""));
        constexpr std::string_view kMethod = "%22method%22%3A%22";
        if (const size_t at = body.find(kMethod); at != body.npos) {
            const size_t start = at + kMethod.size();
            return body.substr(start, body.find('%', start) - start);
        }
        if (url.find("/graphql") != url.npos) return body.find("spUuid\"") != body.npos ? "register reads" : "registers";
        for (const auto& [part, step] : std::map<std::string, std::string>{{"/frontdoor", "frontdoor"},
                                                                           {"/apex/", "token page"},
                                                                           {"/customers", "customers"},
                                                                           {"/cost/", "cost"},
                                                                           {"/reads", "usage"},
                                                                           {"com/myaccount/s/", "home"}}) {
            if (url.find(part) != url.npos) return step;
        }
        return "elsewhere";
    }

    solar::WebReply ask(const solar::WebRequest& request, solar::WebSink& sink) override {
        if (on_ask) on_ask();
        const std::string step = step_of(request);
        asked.push_back({step, std::string(request.url), std::string(request.headers),
                         std::string(request.body.value_or(""))});
        const Answer answer = answers[step];
        if (answer.status == 0) return {answer.outcome, 0};
        for (const auto& [name, value] : answer.headers) sink.on_header(name, value);
        for (size_t at = 0; at < answer.body.size(); at += piece_bytes) {
            if (!sink.on_body(std::string_view(answer.body).substr(at, piece_bytes))) {
                return {solar::Outcome::kStopped, answer.status};
            }
        }
        return {answer.outcome, answer.status};
    }

    std::vector<std::string> steps() const {
        std::vector<std::string> list;
        for (const Asked& each : asked) list.push_back(each.step);
        return list;
    }

    std::map<std::string, Answer> answers;
    std::vector<Asked> asked;
    size_t piece_bytes = 7;
    void (*on_ask)() = nullptr;
};
