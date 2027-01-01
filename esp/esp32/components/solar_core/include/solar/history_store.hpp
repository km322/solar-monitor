#pragma once

#include "solar/energy.hpp"
#include "solar/flash.hpp"
#include "solar/history.hpp"
#include "solar/logger.hpp"
#include "solar/sector_log.hpp"

namespace solar {

/// How the partition is split into the three logs, in whole sectors.
struct Layout {
    uint16_t state = 0;
    uint16_t days = 0;
    uint16_t readings = 0;
    static Layout for_size(size_t flash_bytes);
    size_t bytes() const { return (size_t{state} + days + readings) * kSectorBytes; }
};

/// The history on flash. Only the readings are recorded; the day records and everything in RAM follow from them.
class HistoryStore final : public HistoryReader, public ReadingStore, private DaySink {
   public:
    HistoryStore(Flash& flash, const TimeZone& zone);

    /// Loads what is stored. Call it once, before the other tasks start.
    void open();

    Added add(Time polled, const Readings& readings) override;
    Time newest() const override { return newest_; }
    void drop_after(Time now) override;
    const Host& pvs_host() const override { return pvs_host_; }
    void remember_pvs_host(const Host& host) override;

    /// The address from the settings. A change forgets pvs_host().
    void set_configured_host(const Host& host);

    std::optional<StoredReading> latest() const override { return latest_; }
    std::optional<Time> first_day() const override;
    bool has_grid() const override { return has_grid_; }
    Energy energy(Time from, Time to) const override;
    Peaks peaks(Time from, Time to) const override;
    bool site_read_on(Time midnight) const override;
    std::optional<BelowZero> home_below_zero(Time since) const override;
    std::optional<Time> producing_since(Time now) const override;
    int panel_count() const override { return listed_; }
    PanelInfo panel(int index) const override;
    PanelDay panel_day(uint8_t id, Time midnight) const override;
    PanelPeaks panel_peaks(Time from) const override;
    void visit_readings(Time from, const ReadingVisitor& visitor) const override;
    std::optional<Time> readings_gone_before() const override;
    const DayRecord* next_day(Time& after) const override;

   private:
    struct Panel {
        Serial serial;
        uint32_t first_seen = 0;  ///< 0: at its next reading
        PanelSample last;
        uint8_t model = kMaxModels;  ///< kMaxModels: unknown
        bool saved_last = false;     ///< the state record has its newest reading
    };
    struct BelowZeroHour {
        int32_t lowest = 0;
        uint16_t last_second = 0;
        uint16_t count = 0;
    };
    static constexpr int kBelowZeroHours = kBelowZeroDays * 24 + 1;
    /// A day for a visitor: its totals, and where the rest is (null: in day_).
    struct DayView {
        DayTotals totals;
        const SectorLog::Record* stored;
        Time end() const { return Time{totals.start} + totals.hours * kHourSeconds; }
        Time noon() const { return Time{totals.start} + 12 * kHourSeconds; }
    };

    /// The split that the state was written with; all 0 without one.
    Layout load_state();
    bool write_state();
    /// Moves the newest readings to where they are in a partition that became smaller. The new state comes last, so a
    /// power cut before that only repeats it.
    void take_over(const Layout& former);
    void replay();
    /// Puts what is new in this poll into reading_ and gives new panels an id.
    void gather(Time polled, const Readings& readings);
    /// -1 for a new serial.
    int known_panel(const Serial& serial) const;
    /// The next id or, when all are taken, that of the panel silent for longest; -1 if none was silent for a day.
    /// `heard` has the panels with a new measurement in this poll.
    int add_panel(const PanelReading& panel, const PanelReading* const (&heard)[kMaxPanels]);
    /// kMaxModels when every slot is taken by other panels' models.
    uint8_t model_index(const Model& model);
    bool append_reading();
    /// Brings everything in RAM up to date with reading_, which is stored.
    void count_reading();
    /// Leaves out of reading_ what is about a panel that had an id before.
    void drop_former_panels() const;
    void count_below_zero(Micro home_kw);
    void list_panels();
    void on_day_over(const DayRecord& day) override;

    /// Calls `visit` for every day that may touch `from` or later, oldest first, until it returns false.
    template <class Visit>
    void each_day(Time from, Visit visit) const;
    /// Likewise for the readings, each decoded into reading_, from the sector that holds `from` on.
    template <class Visit>
    void each_reading(Time from, Visit visit) const;
    const DayRecord& whole_day(const DayView& day) const;

    Flash& flash_;
    const TimeZone& zone_;
    SectorLog state_log_;
    SectorLog day_log_;
    SectorLog reading_log_;
    EnergyEngine engine_;
    Layout layout_;
    Host configured_host_;
    Host pvs_host_;
    Model models_[kMaxModels];
    Panel panels_[kMaxPanels];
    int panel_count_ = 0;
    uint8_t order_[kMaxPanels] = {};  ///< ids of the panels with a reading, by serial number
    int listed_ = 0;
    bool has_grid_ = false;
    bool state_changed_ = false;  ///< the newest state record is out of date
    uint32_t newest_ = 0;
    std::optional<StoredReading> latest_;
    BelowZeroHour below_zero_[kBelowZeroHours];
    uint32_t below_zero_hour_ = 0;  ///< the newest one's hour since 1970
    SectorValues writing_;           ///< for the sector being filled
    mutable SectorValues decoding_;  ///< scratch for whoever holds the lock, like the next two
    mutable ReadingRecord reading_;
    mutable DayRecord day_;
    uint8_t buffer_[kStateBytes];  ///< the record being put together
};

}
