#pragma once

#include "solar/card.hpp"
#include "solar/history_store.hpp"
#include "solar/timelapse.hpp"

namespace solar {

/// Copies the history to an SD card: every reading, one spreadsheet file a day; each finished day as a replay; and
/// when the PVS stopped and started answering. The flash stays the history: what the card lacks is copied from there,
/// so a card may be missing for as long as the flash keeps the readings.
class CardCopy {
   public:
    CardCopy(Card& card, const HistoryStore& history, const PollStatus& polls, const Clock& clock, const TimeZone& zone,
             Lock& lock, std::string_view version)
        : card_(card),
          history_(history),
          polls_(polls),
          clock_(clock),
          zone_(zone),
          lock_(lock),
          version_(version) {}

    /// Brings the card up to date. Call it every few seconds, always on the same task.
    void step();

    /// Needs the lock.
    const CardStatus& status() const { return status_; }

    /// For the web server's task, without the lock.
    bool has_replay(Date date) const;
    /// {"panels": [...], "frames": [...]} without the first brace.
    bool send_replay(Date date, Sink& to) const;

   private:
    using Name = Text<40>;
    static Name day_file(Date date);
    static Name replay_file(Date date);

    bool copy();
    void finish(CardState state);
    /// Takes the card out of use, so that the next step starts over with it.
    void give_up(CardState state);
    /// Finds the newest reading on the card, and cuts off what a power cut left half written behind it.
    bool find_copied();
    std::optional<Date> find_first_replay();
    bool copy_readings();
    /// The next reading after copied_, if it is from this day. Needs the lock.
    bool copy_reading(Out& out, Date date);
    void write_reading(Out& out, const ReadingRecord& reading) const;
    bool copy_replays();
    bool copy_replay(Date date);
    bool copy_events();
    bool add_event(const char* event, std::string_view detail);

    Card& card_;
    const HistoryStore& history_;
    const PollStatus& polls_;  ///< needs the lock
    const Clock& clock_;
    const TimeZone& zone_;
    Lock& lock_;
    const std::string_view version_;
    CardStatus status_;
    bool mounted_ = false;
    /// When the newest reading on the card was polled. Later than the history's newest when that one dropped readings
    /// from the future: what it has stored since is not on the card then.
    Time copied_ = 0;
    Time replays_until_ = 0;  ///< the start of the last day whose replay was looked after
    std::optional<Date> first_replay_;
    bool start_noted_ = false;
    bool pvs_answers_ = true;  ///< as the events on the card say
    Timelapse::Panel replayed_[kMaxPanels];
};

}
