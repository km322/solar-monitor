#include "solar/card_copy.hpp"

#include <memory>

#include "expect.hpp"
#include "fake_card.hpp"
#include "fake_pvs.hpp"
#include "made_history.hpp"
#include "sim_flash.hpp"
#include "text_sink.hpp"

using namespace solar;

namespace {

constexpr Date kMonday{2026, 11, 9};
constexpr char kHeader[] = "time,device,power_kw,lifetime_kwh,temperature_c,dc_volts,unix_time\r\n";

bool has(const std::string& text, std::string_view part) { return text.find(part) != std::string::npos; }

/// A board with a history and a card.
struct Board {
    explicit Board(int sectors = 200) : flash(sectors) {
        store.open();
        start();
    }
    void start() { copy = std::make_unique<CardCopy>(card, store, polls, clock, los_angeles(), lock, "0.9.1"); }
    void add(const Poll& poll) {
        store.add(poll.time, poll.readings);
        clock.time = poll.time;
        polls.last = poll.time;
        polls.ok = true;
    }
    CardState step() {
        copy->step();
        return copy->status().state;
    }
    /// The rows of all days, without the events and the replays.
    std::string rows() const {
        std::string text;
        for (const auto& [name, file] : card.files) {
            if (std::isdigit(name[0]) && has(name, ".csv") && !has(name, ".old")) text += file;
        }
        return text;
    }

    SimFlash flash;
    HistoryStore store{flash, los_angeles()};
    FakeCard card;
    FakeClock clock;
    FakeLock lock;
    PollStatus polls;
    std::unique_ptr<CardCopy> copy;
};

std::vector<Poll> some_days(int days, int panels = 3, int seconds = 1800) {
    return MadeHouse(panels).polls(minutes_into(kMonday, 0), minutes_into(add_days(kMonday, days), 0), seconds);
}

std::string replay_text(Board& board, Date date) {
    const ApiContext context{board.store, los_angeles(), board.polls, "", board.store.newest()};
    static Timelapse::Panel panels[kMaxPanels];
    return json_text([&](Json& json) {
        Timelapse timelapse(context, date, panels);
        json.begin_object();
        timelapse.write_day(json);
        while (timelapse.write_next(json)) {
        }
        json.end_object();
    });
}

void test_a_reading() {
    Board board;
    Poll poll;
    poll.time = minutes_into(kMonday, 12 * 60) + 45;
    PanelReading& panel = poll.readings.panels[poll.readings.panel_count++];
    panel.serial = Serial("E2");
    panel.measured = poll.time - 45;
    panel.power_kw = 212'400;
    panel.lifetime_kwh = 1'500'250'000;
    panel.temp_c10 = 315;
    LiveValues& live = poll.readings.live;
    live.time = poll.time;
    live.solar_kw = 212'400;
    live.solar_kwh = 23'000 * kOne;
    live.grid_kw = -100'000;
    board.add(poll);
    EXPECT(board.step() == CardState::kSaving);
    EXPECT(board.card.files.at("2026/2026-11-09.csv") ==
           std::string(kHeader) + "2026-11-09 12:00:00,E2,0.2124,1500.25,31.5,,1794254400\r\n"
                                  "2026-11-09 12:00:45,solar,0.2124,23000.0,,,1794254445\r\n"
                                  "2026-11-09 12:00:45,home,,,,,1794254445\r\n"
                                  "2026-11-09 12:00:45,grid,-0.1,,,,1794254445\r\n");
    EXPECT(board.card.files.at("events.csv") ==
           "time,event,detail\r\n2026-11-09 12:00:45,board started,\"0.9.1\"\r\n");
    const int changes = board.card.changes;
    EXPECT(board.step() == CardState::kSaving && board.card.changes == changes);
}

/// The same files come out whether the card was there all the time, came late, was away, or the board restarted.
void test_whatever_the_card_missed_is_copied() {
    const std::vector<Poll> polls = some_days(4);
    Board always, late, away;
    for (size_t i = 0; i < polls.size(); ++i) {
        for (Board* board : {&always, &late, &away}) board->add(polls[i]);
        EXPECT(always.step() == CardState::kSaving);
        away.card.out = i % 50 > 20;
        EXPECT(away.step() == (away.card.out ? CardState::kNoCard : CardState::kSaving));
        if (i % 30 == 0) away.start();
    }
    away.card.out = false;
    away.step();
    late.step();
    EXPECT(always.card.files.count("2026/2026-11-12.csv") && always.card.files.count("replay/2026/2026-11-11.json"));
    EXPECT(!always.card.files.count("replay/2026/2026-11-12.json"));
    EXPECT(late.rows() == always.rows() && away.rows() == always.rows());
    late.card.files.erase("events.csv");
    always.card.files.erase("events.csv");
    EXPECT(late.card.files == always.card.files);
}

/// The power goes at each change of the card in turn, and the next start makes every file whole again.
void test_power_cuts() {
    const std::vector<Poll> polls = some_days(2, 20);
    const auto run = [&](Board& board) {
        for (size_t i = 0; i < polls.size(); ++i) {
            board.add(polls[i]);
            if (i % 9 == 8 || i + 1 == polls.size()) board.step();
            if (!board.card.out) continue;
            board.card.out = false;
            board.start();
            EXPECT(board.step() == CardState::kSaving);
        }
        board.card.files.erase("events.csv");
        board.card.files.erase("replay/new.json");
    };
    Board whole;
    run(whole);
    EXPECT(whole.card.changes > 40);
    for (int cut = 1; cut <= whole.card.changes; ++cut) {
        Board board;
        board.card.cut_at = cut;
        run(board);
        EXPECT(board.card.files == whole.card.files);
    }
}

void test_a_replay_outlives_the_readings() {
    Board board(48);
    const std::vector<Poll> polls = some_days(40, 6, 300);
    const Date date = add_days(kMonday, 4);
    std::string expected;
    for (const Poll& poll : polls) {
        board.add(poll);
        if (poll.time % 3600 < 300) board.step();
        if (expected.empty() && poll.time > minutes_into(add_days(date, 1), 4 * 60)) {
            expected = replay_text(board, date);
        }
    }
    EXPECT(first_whole_day(board.store) > minutes_into(add_days(date, 1), 0));
    EXPECT(board.copy->has_replay(date) && !board.copy->has_replay(add_days(kMonday, -1)));
    TextSink sent;
    EXPECT(board.copy->send_replay(date, sent) && "{" + sent.text == expected && has(sent.text, R"("power_w")"));
    EXPECT(board.copy->status().first_replay == kMonday);
    board.start();
    board.step();
    EXPECT(board.copy->status().first_replay == kMonday);
}

/// The ring goes on while the card opens the file for the oldest whole day: that day gets no replay without frames.
void test_a_day_whose_readings_go_meanwhile() {
    Board board(64);
    const std::vector<Poll> polls = some_days(40, 6, 300);
    size_t next = 0;
    while (first_whole_day(board.store) == 0) board.add(polls[next++]);
    const Date oldest = add_days(los_angeles().date(first_whole_day(board.store)), 1);
    board.card.on_open = [&](const std::string& name) {
        if (name != "replay/new.json") return;
        while (first_whole_day(board.store) <= los_angeles().midnight(oldest)) board.add(polls[next++]);
    };
    for (int i = 0; i < 2; ++i) EXPECT(board.step() == CardState::kSaving);
    EXPECT(!board.copy->has_replay(oldest));
    EXPECT(board.copy->has_replay(add_days(oldest, 1)));
    EXPECT(board.copy->status().first_replay == add_days(oldest, 1));
}

void test_a_card_that_does_not_work() {
    Board board;
    const std::vector<Poll> polls = some_days(1);
    board.add(polls[0]);
    board.card.result = Card::Mount::kWrongFormat;
    EXPECT(board.step() == CardState::kWrongFormat && board.card.files.empty());
    board.card.result = Card::Mount::kReady;
    board.card.free = 1000;
    EXPECT(board.step() == CardState::kFull && board.card.files.empty());
    board.card.free = 30'000'000'000;
    board.card.cut_at = 5;
    EXPECT(board.step() == CardState::kFailing);
    EXPECT(board.step() == CardState::kNoCard);
    board.card.out = false;
    EXPECT(board.step() == CardState::kSaving && board.copy->status().free_bytes == board.card.free);
}

/// A program that saved a day's file in another form does not lose it, and the day is written again.
void test_a_file_that_was_changed() {
    Board board;
    const std::vector<Poll> polls = some_days(1);
    board.add(polls[0]);
    board.step();
    const std::string good = board.rows();
    const std::string row = good.substr(0, good.size() - 2);
    for (const std::string& changed : {std::string("my notes"), row + ",my note\r\n", row + ",-1e99\r\n",
                                       row + ",-99999999999999999999\r\n"}) {
        board.card.files["2026/2026-11-09.csv"] = changed;
        board.start();
        EXPECT(board.step() == CardState::kSaving && board.rows() == good);
        EXPECT(board.card.files.at("2026/2026-11-09.csv.old") == changed);
    }
}

void test_readings_from_the_future_that_were_dropped() {
    Board board;
    const std::vector<Poll> polls = some_days(3);
    board.add(polls[0]);
    board.add(polls[120]);
    board.step();
    board.store.drop_after(polls[1].time);
    board.add(polls[1]);
    board.step();
    EXPECT(has(board.card.files.at("2026/2026-11-09.csv"), std::to_string(polls[1].time)));
}

void test_events() {
    Board board;
    const std::vector<Poll> polls = some_days(1);
    board.clock.set_ = false;
    board.step();
    EXPECT(!board.card.files.count("events.csv"));
    board.clock.set_ = true;
    board.add(polls[0]);
    board.step();
    board.polls.ok = false;
    board.polls.error.assign("PVSError: no \"answer\", sorry");
    board.step();
    board.step();
    board.add(polls[1]);
    board.polls.error = {};
    board.step();
    const std::string& events = board.card.files.at("events.csv");
    EXPECT(events ==
           "time,event,detail\r\n"
           "2026-11-09 00:00:45,board started,\"0.9.1\"\r\n"
           "2026-11-09 00:00:45,no reading,\"PVSError: no 'answer', sorry\"\r\n"
           "2026-11-09 00:30:45,PVS answers again,\"\"\r\n");
}

void test_pins() {
    const std::optional<CardPins> pins = parse_card_pins("5, 18,23 ,19");
    EXPECT(pins && pins->cs == 5 && pins->sck == 18 && pins->mosi == 23 && pins->miso == 19);
    for (const char* wrong :
         {"", "5", "5,18,23", "5,18,23,", "5,18,23,18", "5,18,23,64", "5,18,23,-1", "5,18,23,19,2"}) {
        EXPECT(!parse_card_pins(wrong));
    }
}

}

int main() {
    test_a_reading();
    test_whatever_the_card_missed_is_copied();
    test_power_cuts();
    test_a_replay_outlives_the_readings();
    test_a_day_whose_readings_go_meanwhile();
    test_a_card_that_does_not_work();
    test_a_file_that_was_changed();
    test_readings_from_the_future_that_were_dropped();
    test_events();
    test_pins();
}
