#include <chrono>
#include <iostream>
#include <memory>
#include <string>
#include <vector>

#include "relay_internet.hpp"
#include "solar/pge_client.hpp"

namespace {

/// The computer's own, or one that stands still at the time it was given.
class ComputerClock final : public solar::Clock {
   public:
    solar::Time now() const override {
        return time ? time : std::chrono::duration_cast<std::chrono::seconds>(system().time_since_epoch()).count();
    }
    bool is_set() const override { return true; }
    uint64_t uptime_ms() const override {
        const auto uptime = std::chrono::steady_clock::now().time_since_epoch();
        return static_cast<uint64_t>(std::chrono::duration_cast<std::chrono::milliseconds>(uptime).count());
    }
    std::optional<uint64_t> internet_age_ms() const override { return 0; }
    solar::Time built() const override { return 0; }
    void set(solar::Time) override {}

    solar::Time time = 0;

   private:
    static std::chrono::system_clock::time_point system() { return std::chrono::system_clock::now(); }
};

const char* to_text(solar::PgeClient::Result result) {
    switch (result) {
        case solar::PgeClient::Result::kOk: return "ok";
        case solar::PgeClient::Result::kNeedsCode: return "code";
        case solar::PgeClient::Result::kRejected: return "rejected";
        case solar::PgeClient::Result::kFailed: return "failed";
        case solar::PgeClient::Result::kNothingToRead: return "nothing";
    }
    return "";
}

std::vector<std::string> split(const std::string& line) {
    std::vector<std::string> words(1);
    for (const char c : line) c == '\t' ? words.emplace_back() : words.back() += c;
    return words;
}

/// PG&E's own text, without a tab or a line break.
std::string one_word(std::string_view text) {
    std::string word(text);
    for (char& c : word) {
        if (static_cast<unsigned char>(c) < ' ') c = ' ';
    }
    return word;
}

}

/// PgeClient for tools/pge_try.py. Its commands come one per line, with a tab between words:
///
///     login <time or 0> <username> <password> <account> <browser cookie> <validation cookie>
///     pull <days>
///     choose <option>
///     submit <code>
///     hours
///
/// Each is answered with one line: the result and the problem, after "code" the places PG&E can send one to, and after
/// `hours` pairs of an hour's start and its energy in millionths of a kWh.
int main() {
    RelayInternet internet;
    ComputerClock clock;
    std::vector<std::string> login;
    solar::PgeLogin views;
    std::unique_ptr<solar::PgeClient> client;
    for (std::string line; std::getline(std::cin, line); std::cout << std::endl) {
        const std::vector<std::string> words = split(line);
        const std::string& command = words[0];
        if (command == "login") {
            login = words;
            clock.time = std::stoll(login[1]);
            views = {login[2], login[3], login[4]};
            client = std::make_unique<solar::PgeClient>(internet, clock, views);
            client->login_data().browser_cookie.assign(login[5]);
            client->login_data().validation_cookie.assign(login[6]);
            continue;
        }
        if (command == "hours") {
            const solar::PgeHours& hours = client->hours();
            for (solar::Time start = hours.first(); start < hours.end(); start += solar::kHourSeconds) {
                if (const auto net = hours.net(start)) std::cout << start << '\t' << *net << '\t';
            }
            continue;
        }
        const solar::PgeOption option = words[1] == "Email" ? solar::PgeOption::kEmail : solar::PgeOption::kPhone;
        const auto result = command == "pull"     ? client->pull(clock.now() - std::stoll(words[1]) * solar::kDaySeconds)
                            : command == "choose" ? client->choose(option)
                                                  : client->submit(words[1]);
        std::cout << to_text(result) << '\t' << one_word(client->problem());
        if (result != solar::PgeClient::Result::kNeedsCode) continue;
        for (const solar::PgeOption place : {solar::PgeOption::kEmail, solar::PgeOption::kPhone}) {
            std::cout << '\t' << one_word(client->option_label(place));
        }
    }
}
