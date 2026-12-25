#pragma once

#include "solar/api.hpp"
#include "solar/energy.hpp"

namespace solar {

/// GET /api/timelapse: one day of every panel. It is written a frame (at most 1.5 KB) at a time, so that a slow
/// browser never holds the lock for long. A day has frames while every reading that its energy needs is still
/// stored: its own, and those of the kPanelLookback before it.
class Timelapse {
   public:
    static constexpr int kFrameSeconds = 300;

    /// A panel, up to the last frame written. All of them together are too much for a stack.
    struct Panel {
        PanelCounter counter;
        PanelDayRecord today;
        uint32_t bad_until = 0;           ///< its readings before this are bad
        std::optional<int32_t> power_kw;  ///< in this frame
        bool shown = false;
    };

    Timelapse(const ApiContext& context, Date date, Panel (&panels)[kMaxPanels]);

    /// This and write_next() need the lock.
    void write_start(Json& json);
    /// The next frame, or the end of the answer; false after that.
    bool write_next(Json& json);

   private:
    void write_neighbours(Json& json);
    void write_panels(Json& json);
    /// Counts the days before, for what the day's energy starts from, and finds the first and last frame.
    void prepare();
    /// Counts the readings of the next frame; false if there are none.
    bool count_frame();
    void write_frame(Json& json);
    /// When the counter of a panel whose low readings began in this frame recovers that day; 0 = it doesn't.
    uint32_t recovery(uint8_t id) const;
    /// Calls `visit(sample, polled)` for the shown panels' readings measured from `from` until `to`, in the order
    /// they came, until it returns false. Leaves out those that came after the day was stored.
    template <class Visit>
    void each_sample(Time from, Time to, Visit visit) const;

    const ApiContext& context_;
    const Date date_;
    const Time start_, end_;
    Panel (&panels_)[kMaxPanels];  ///< by id
    uint8_t ids_[kMaxPanels];      ///< by number
    int count_ = 0;
    bool whole_ = false;  ///< every reading that the energy needs is stored
    Time frame_;          ///< the next one
    Time last_frame_ = 0;
    Time longest_delay_ = kCloseSeconds;  ///< between measuring and polling
};

}
