# The ESP32 version: how it stores, adds up and answers

The board does by itself what the Python app does: read the PVS every 5 minutes, keep the history,
serve the dashboard. `main/` is a thin layer over ESP-IDF; everything that decides something is in
`components/solar_core`, plain C++17 without ESP-IDF, heap use, exceptions or RTTI, tested on a
computer. The headers in `include/solar/` are the contract; this file says why they are the way they are.

**No real board has run this yet.** Everything measured here comes from a computer or from the QEMU emulator with
the practice PVS. The Wi-Fi, the setup network with its DNS server, the scan for Wi-Fi names and the BOOT button
have only been compiled for a chip, because the emulator has none of them. The same goes for the driver of the display.

Left out on the board: money, filling outages from PG&E's data, battery values.

| Task | Does | Stack | Lock |
| --- | --- | --- | --- |
| PVS task (`PvsWorker`) | polls, live readings, search, connection test, PG&E, updates: one secure connection at a time | 10 KB | only while storing |
| Web server task (`Dashboard`) | every answer, one after the other | 10 KB | for an answer, 20 s at most; for CSV a day at a time, for a replay a frame |
| Card task (`CardCopy`), only with an SD card | copies what the card lacks, every 10 s | 6 KB | for a reading, or a frame of a replay |
| Display task, only with a display | reads what to show every 30 s, draws it 5 times a second | 5 KB | only while reading |
| Watch (timer) | restarts the board when it can't go on by itself | | none |

## 1. What is stored, and when

**The readings are the only truth.** Day records are worked out from them, by the same code after a
restart as while running.

| Log | One record | Written | Kept |
| --- | --- | --- | --- |
| readings | one poll: site values, and every panel with a new measurement | after each good poll | 5 to 20 days |
| days | one local day: hourly solar, home, grid; each panel's kWh; totals | once, when the day has been over for 3 hours | 5 to 8 years |
| state | panel serials and models, PVS addresses, layout | a new panel, a panel silent for a day, a new address | the newest |

RAM holds the running counters and the open days. After a restart it is rebuilt by replaying the
readings, so there is nothing to save when the power goes.

### One new reading (`HistoryStore::add`)

1. If a panel is new: write a state record, so that no reading ever refers to an unknown panel.
2. Append the reading.
3. Count it, and append the record of each day that is over.

A power cut before 2 is complete loses this reading. After it, the replay at the next start does the rest.

### When a reading becomes final

A counter that suddenly shows almost nothing has either started over or sent a few bad reads. Only what
comes next tells which. Python always knows what comes next. The board waits: a reading is **final 2.5
hours after it was taken**. Until then the last hours are worked out again with every new reading, from a
window of at most 40 readings in RAM (`EnergyEngine::update`), and that is what the dashboard shows.

A day is written 3 hours after it ends. 2.5 hours plus the longest regular interval (25 minutes) is less,
so it is made of final hours only and **never has to be changed**.

### Energy math

All kW and kWh are whole millionths in 64 bits (`Micro`), the PVS's own resolution. When an interval
is shared over an hour edge, the first part is rounded and the second is the rest, so sums are exact
and equal on every chip.

Everything is kept per hour, because all History charts are sums of whole local hours. Local hours
are UTC hours in every zone offered (whole-hour offsets only), so 23- and 25-hour days need nothing special.

| Python rule | Here, one reading at a time (`SiteSums`, `EnergyEngine`) |
| --- | --- |
| up to 25 min between readings: shared over the hours by time | the same |
| longer: all of it in the hour the data resumes, "estimated" from 1 Wh | the hour of `t1 - 1`, also when it's in another day |
| `complete`: regular solar intervals cover the bucket | seconds covered per hour; an hour is full at 3600, a day when all its hours are |
| change of source: interval lost, every bucket it touches estimated | counters start over; every hour of an open day from the last reading to this one is flagged |
| faster than 100 kW (site) or 1 kW (panel): dropped | the same; a fall of up to 0.01 kWh counts as 0 |
| a drop below a tenth: the first later value above that decides. From nine tenths of the old value on they were bad reads; below, the counter started over and climbs back step by step | the same, if that value comes within the window |
| a counter's first reading below a tenth of the next one, which is over 1 kWh: a bad read | the same; counting starts at the second |
| net = home - solar, else the grid counter | per interval, see below |
| panel day: baseline from at most 3 days before | the same; a panel's energy goes to the local day of `t1 - 1` |

**Grid.** With a valid solar and home interval over the same `[t0, t1]`, grid = home - solar, hour by
hour. If not, the grid counter's own change over `[t0, t1]` counts when it is believable, no part of it
already has a home - solar value, and one of these holds: solar or home had no value at `t0` or `t1`, or
both have a valid interval around `[t0, t1]`. While both are in the same bad run nothing is taken:
home - solar will cover it.

**The check against PG&E** needs the grid counter by itself. A backwards sensor makes the PVS's home counter fall, so
an hour's `grid` lacks the intervals that are not valid, in just the hours the check is for. `HourRecord::metered` is the
counter's own change over the hour, when its readings have no gap there. The charts don't use it: they show what the
Python app shows. In a stored day it is in whole Wh, so an hour within 13 Wh of
the limit may be flagged on one side only.

**Panels** are counted once, when the reading comes. A drop is taken as a reset, but the day's numbers
from before it are kept. If the counter is back at nine tenths while it is still that day, they are put
back and the energy is counted from there. Still low 2.5 hours after the first low reading, or above a tenth
but not back: it did start over.

**Red panels.** Producing time `G` grows by `min(gap, 25 min)` with each reading above 0.05 kW. Each
panel remembers `G` when it last had made more than 1 Wh. Red needs 24 h of `G` since then; a panel
without any interval in those 24 h is not judged.

**Chart scales** read only the day totals, 36 bytes of each record: the best hour and day that aren't estimated, and
the best week, month and year, from two years back, with the panels' rating as the floor. They are worked out for each
answer, not kept. **Home below zero** keeps the lowest value, last time and count per hour for 169 hours.

### The replay of a day (`Timelapse`)

`/api/timelapse` counts the stored readings again, with the `PanelCounter` that the engine uses too. So a panel's last
value is what `/api/panels/<sn>` has for that day.

- It starts with the 3 days before, for what each panel's energy is measured from. When the readings ring has gone
  round, a day has frames only if all readings of those 3 days are still there too: in June 11 days back with 20
  panels, 3 with 48 and 1 with 64.
- Then it reads one frame (5 minutes) after the other, and between them the lock is free. A frame may be in several polls:
  the start finds the longest time between measuring and polling, and each frame looks that far ahead. The order of the
  readings doesn't matter.
- The energy of a frame must never be taken back. The engine counts low readings as a reset until the counter is back;
  the replay looks ahead at the first one, and leaves bad reads out.

### Worked examples

Each was worked out by hand and then checked with the Python app and the model described below: all the
same. Each is a test in `tests/test_energy.cpp`. "Gap" is an interval over 25 minutes.

1. **PVS restart over midnight** (it restarts every night). Home counter 9000.1 at 23:50:45 and 9000.5 at
   00:10:45: 20 minutes, 0.4 kWh. To midnight are 555 of 1200 s: 0.185 kWh go to 11 PM, the other 0.215 to
   12 AM. Not estimated.
2. **Longer outage over midnight.** 9000.1 at 23:40:45 and 9003.9 at 06:10:45: a gap. All 3.8 kWh go to the
   6 AM hour of the new day, estimated. The day before gets nothing after 23:40:45; neither day is complete.
3. **Clocks forward.** Readings at 1:50:45 and 3:05:45 are 15 real minutes apart, so no gap: 555 of 900 s go
   to 1 AM and 345 to 3 AM. The day has 23 hours, and all of them can be full.
4. **Clocks back.** The day has 25 hours. The two 1 AM hours are different UTC hours and stay apart.
5. **Reset.** Solar counter 23000.5 at 1:00 PM, 0.02 at 1:05, 0.42 at 1:10. Those 5 minutes give no solar and
   no home - solar, so the 1 PM hour is not complete. Counting goes on from 0.02.
6. **One bad read.** 23000.5 at 1:00 PM, 0 at 1:05, 23001.3 at 1:10. For 5 minutes it looks like example 5. Then
   the change from 1:00 to 1:10 counts as one interval: 0.8 kWh, the hour full, grid = home - solar.

### How far this is checked

`tools/compare_energy.py` gives the same histories to the Python app and to the board's code (`tests/host`), asks both
at several moments, and compares every hour, day, week, month, year, panel day and panel color. The board is restarted
before every other question.

- 21 situations: normal days, both time changes, outages (20 min, 6 h, 4 days, over midnight), resets at 3:00, 13:00
  and 23:00, one panel's reset, bad reads, missing values, changes of source, no home meter, dead, silent and new
  panels. No difference above the rounding in the table below.
- 200 random weeks with 3 to 7 faults each, the same ones in every run: no difference either.
- Hours and days come from one pass of the Python app over all readings, not from its day chart, and the random bad
  reads of a panel are kept off the night and off its last readings of a day: the table says why.

The chart scales and home below zero are compared by the contract test only.

### Where the answers differ from the Python app

| What | When | Why it is fine |
| --- | --- | --- |
| kWh differ by up to 0.000002 | an interval crosses an hour | rounding once instead of never; far below what is shown |
| an hour differs by up to 0.0015 kWh, its net by 0.003 | the day chart of an earlier day | day records have whole Wh (section 2), and the page shows 10. All totals are exact, the day's hours of solar and home add up to them, and so do weeks, months and years |
| the PVS's side of the check against PG&E differs by up to 0.013 kWh in an hour, and by up to 0.01 for each compared hour of a day or of 60 days | days that are stored | the same whole Wh, and a grid counter within 0.01 kWh of the hour's grid is left out (section 2); an hour is flagged from 0.5 kWh on |
| a panel's day differs by up to 0.001 kWh | an earlier day | the same. The PVS's own panel counters move in steps of half a Wh |
| panels differ by up to 0.05 W and 0.00002 kWh | now, today and in a replay | readings have 0.1 W and 0.01 Wh of a panel, and the page shows whole watts |
| Day chart, hours next to midnight | bad reads or missing values across midnight | Python's day chart sees only 3 readings before and 1 after the day, and then disagrees with its own week chart. The board always agrees with the week chart |
| a drop stays a reset | the counter comes back after more than 2.5 h | bad reads last minutes. Python looks ahead without limit and takes any jump back for the end of bad reads |
| a panel's bad reads count as another reset | they come within 2.5 h after its counter really started over, while it is still below a tenth of its old value | one panel, one day, a fraction of a kWh. The board remembers one drop per panel |
| a panel's energy around bad reads | they go on over midnight, or are its last readings of a day | one panel, one day. The board finds the way back to the good value, Python only if it is among the 3 readings before the day |
| a gap of exactly 1 Wh is estimated | always | Python's floats often make it a hair less |
| a panel reading is ignored | it is over 10 minutes in the future, or it is a 65th serial number while no panel has been silent for a day | the PVS's clock is wrong; more panels than any PVS6 has |
| a panel reading counts before its time has come | the PVS's clock is up to 10 minutes ahead | Python has it in its next answer |
| `/api/timelapse` has no frames for an older day, and `first` and `prev` leave it out | a reading of that day or of the 3 days before it is gone | nobody could say anymore how much its panels had made when |
| a value above 10^9 kW or kWh counts as missing | always | it can only be garbage |
| "estimated" after exactly 0.001 kWh | a gap brought exactly that much | the board flags it; for Python, 709.060563 - 709.059563 is a little less than 0.001 |
| hours not flagged estimated | days without any reading, before a change of source | the page shows "No data" for them either way |
| late panel reading is ignored | it arrives over 3 h after midnight for a day already written | the PVS reports every 5 minutes; after an outage the days are written only after the panels were added |
| red takes 24 h of producing time again | the board restarted and fewer sunny hours are still kept (dark winter weeks) | errs to "not red" |
| home below zero counts whole hours | the edge at 7 days | up to an hour more |
| best panel day counts whole days | the 30-day edge | the scale changes by at most one day's best |
| first `/api/live` answers `{"ok": false}` | nobody had Home open | the page shows the 5-minute values until the next request 5 s later |
| `/api/check`: "steps" first, other tips, no MAC address | always | it is sent while it runs. A second one at the same time gets 503 |
| `/api/` answers 503 | the clock isn't set yet | seconds after a start; without internet, until the PVS has answered |
| temperature to 0.1 degrees | always | the page shows whole degrees |
| a panel's day says 0 where Python has no value | no reading of that day gave an interval, after one that did the day before | Python sees only the 3 readings before the day. Neither side counts any energy |
| username: only A to Z in any case | a username with accents | setup is the only place to type it |
| last poll's error | gone after a restart | the next poll sets it |
| scale of week charts | the time zone was changed | a day already written stays a day of the old zone, so the best day so far may differ a little |
| time zones | only whole-hour ones of the US, Canada, Mexico, by the rules of tzdata 2026f | the PVS is sold in the US; a change of the law needs new firmware |

## 2. On flash

Partition `history`: 248 sectors of 4096 bytes, split by `Layout::for_size` into 4 for the state, 116
for days and 128 for readings. The split in use is in the state record, so later firmware keeps it.

It was 616 sectors before version 0.12.0. The Update button needs a second place for the program, and 4 MB have no more
room. Two things had to stay:

- **5 years of days** in every house whose grid counter is right. 116 sectors are the fewest that give 64 panels that.
- **7 days of readings** in June with 48 panels: home below zero is counted from them after each start, and an update is
  a start. The readings have all that the days don't need, which also gives the replay more days.

So both kinds of record became smaller, by rounding what is far finer than anything shown:

| | Version 1 | Version 2 | Saves with 48 panels |
| --- | --- | --- | --- |
| day: hours and panels | millionths of a kWh | whole Wh, panels with as many bits as the largest needs | a third |
| reading: panels | mW and millionths of a kWh | 0.1 W and 0.01 Wh | a fifth |

What charts of weeks and more are made of stays exact: a day's totals, and the site's readings. In a day record
the **running sum** is rounded and not each value, so any run of hours or panels is at most 1 Wh off, however
long it is. When it is read, the hour with the most energy gets what is missing to the exact total, at most half a Wh.

Two other ways were measured and left out. Panel days as differences from the one before are up to 12 % larger, because
panels differ more than that saves. Readings in whole W and Wh would save 31 % instead, but then a panel's 1 Wh after a
gap would be flagged "estimated" in other cases than in the Python app.

Each log is a ring of sectors (`sector_log.hpp`), written front to back:

```
sector  'S' kind version FF | u32 sequence | u32 time of first record | u32 crc    16 bytes
record  u16 size | u8 0 | u8 FF, else withdrawn | u32 crc | payload | FF to a multiple of 4
```

Sequence n is always in sector (n - 1) mod the ring's size. A record never crosses a sector. The record's crc covers its
first three bytes and the payload; the sector's covers the 12 bytes before it.

All numbers are little-endian. `uv` is an unsigned number with 7 bits in a byte, low bits first; `sv` is the `uv` of
`(n << 1) ^ (n >> 63)`, so small negative numbers stay short. kW and kWh are millionths, times are unix seconds. A
**panel's id** is its place in the state's list, 0 to 63. When all are taken, a new serial gets the id of the panel that
has been silent for longest, if that is over a day and it has no new measurement in the same poll; what was stored before
its "first seen" then belongs to nobody.

A **reading**. A panel costs about 8 bytes. The differences start over in each sector, so any sector can be read on
its own:

```
u32  polled at
u8   bit 0 from the meters, 1 has site values, 2 has PVS time, 3 has panels, 4 some panels have flags
u8   bit 0 solar kW, 1 grid kW, 2 home kW, 3 solar kWh, 4 grid kWh, 5 home kWh: which site values there are
sv   PVS time - polled at                                          if bit 2
sv   each kW, then each kWh - the same one before it in this sector
     the rest only if bit 3:
sv   measured at - polled at                                       the time that most panels share
u8   n, then n bytes: bit i = panel id i has a new measurement
n    bytes: bit i = panel id i starts with flags                   if bit 4
     each panel by id:
u8     flags: bit 0 no power, 1 no lifetime, 2 no temperature, 3 no volts, 4 own time
sv     its own time - the shared one                               if its bit 4
sv     power in 0.1 W
sv     lifetime in 0.01 Wh, 0.1 degrees C, 0.1 V: each - the one before it in this sector
```

Version 1 had mW and millionths of a kWh in the last two lines.

A **day**. Its first 36 bytes are all that totals and scales need:

```
u32  start           u8  hours (23 to 25)     u8  full hours
u8   flags: 1 solar, 2 home, 4 grid, 8 estimated, 16 hours have flags of their own, 32 panels, 64 best hour
i40  solar, home, grid
u32  best hour       u32 highest panel power  u32 best panel     u16 site readings
u8   flags of all hours, or one byte for each hour (kHour... in records.hpp)
     each hour in Wh: uv solar, uv home, sv grid; grid is left out where it is home - solar
                      sv metered, only where it is over 0.01 kWh from grid, or the hour has no whole grid
u8   n, then n bytes: bit i = panel id i had a reading             if there are panels
u8   bit 0 n bytes follow for the estimated ones, 1 n bytes for those without a known energy
u8   b, then b bits for each known energy in Wh, low bits first
```

Version 1 had 40 bytes at the front: u16 flags, a u8 0 behind grid, u32 site readings. Its hours were in millionths of a
kWh, and its energies `sv` of the difference from the one before.

The **state**, 3656 bytes, always complete:

```
u16  sectors of the state, the days and the readings
u8   1 = a grid counter has been seen         u8  number of panels
64   bytes the PVS's address from the settings, 64 bytes where it last answered
8 x  24 bytes: model names
64 x u16 model  24 bytes serial  u32 first seen  u32 last seen  i32 power  i64 lifetime kWh  i16 0.1 degrees C
     u16 0.1 V  u16 which of these four are known (bits 0 to 3)
```

A panel's last reading in the state only matters once it has been silent for a day; for the others the readings have
newer ones.

| Made-up house, June | Day record | Days kept | Readings kept | Replay goes back |
| --- | --- | --- | --- | --- |
| 20 panels of 330 W | 168 B | 7.6 years | 15.5 days | 11 days |
| 48 panels of 330 W | 216 B | 5.7 years | 7.4 days | 3 days |
| 48 panels of 420 W, big home | 220 B | 5.7 years | 7.4 days | 3 days |
| 64 panels of 420 W | 248 B | 5.0 years | 5.4 days | 1 day |

`test_sizes()` in `tests/test_history_store.cpp` works these out with the real store, and fails when one gets worse. One
sector of each ring is always the one being erased or filled, so 115 and 127 count. Sizes include the 8-byte header. **A
day record must stay at or below 252 bytes**: then 16 fit in a sector and 115 sectors hold 5 years. A day with an outage
has 24 bytes more, for a byte of flags per hour; if every single day were like that, 48 panels would still keep 5 years
and 64 panels 4.7. An hour whose grid counter disagrees with home - solar takes 2 or 3 bytes more: if every hour were
like that, 20 panels would keep 5.7 years, 48 panels 4.4 and 64 panels 4.1. In December, when panels sleep longer, the
readings of 20, 48 and 64 panels go back about 21, 11 and 8 days.

**Finding a time.** The partition is mapped into memory, so records are read in place. `seek()` looks
at the headers of one log (at most 128) and starts at the right sector. A year or lifetime chart decodes
only day totals, but checks the crc of every record, which are 470 KB at most. 1.3 MB took the emulated board 34 ms.

**Power cuts.** A write that is cut leaves the 256-byte pages before it done; in the page being written any
of the bits may be missing. An erase that is cut may leave anything. A torn record has a wrong crc: it is
skipped and the next record starts a new sector. A torn sector header makes the sector count as empty; sectors
are always erased before use. After a start, a newest sector without a single good record is used again, so cuts in a
row cannot eat up the ring. A record that does not read back right is written again; if both copies turn out to be
good, the second one is skipped.

`tests/test_power_cuts.cpp` simulates this for the whole store: 3 days with a time change, an outage and bad reads
over midnight and a new panel, cut at every write and erase, 5 kinds of damage each, and a second cut during the
recovery for one in five. 2,532 runs: each ends with the days, hours and panels of an uncut run, or of one without the
reading that was being stored.

**Wrong clock.** `drop_after` first writes a state without panel readings from the future, or a panel would seem
silent until that day. Then it withdraws records that lie in the future by clearing one byte each, newest first, **day
records before readings**. The other way round, a cut in between left a day closed for good with only part of its
readings. The same test covers it: 2,634 runs, none wrong. It also cuts the move from the larger partition at each of
its 89 writes and erases, in 5 ways.

**Wear.** A reading sector is erased once per trip around the ring: with 48 panels every 7.4 days, about 500
times in 10 years. Flash is rated for 100,000.

**Versions.** Each sector has its format's version. New firmware must read all older ones; a new
version starts with the next sector. Unknown versions are skipped, never erased early.

**A new version must not rewrite old data while it is on trial** (section 6). The version before it may come back, and
it only skips what it doesn't know. So a new version may add records in a new format from its first minute: if it
fails, those few are lost and nothing else. But converting records, moving them, or changing the form of the settings
or the roof drawing has to wait until it has proved itself.

**From the larger partition** (version 0.11.3 and older, over USB). The days and the state stay where they are. The
old readings lie behind the end of the partition now, so `HistoryFlash` maps what was the history before, and `open()`
sees in the state where they were. `SectorLog::take_over` copies the newest 128 sectors to their new place with their
numbers, and the state with the new split is written last: until then a power cut only means that the copy starts
again. Nothing else writes to the old place before the first update by button. 48 panels keep their last 6.4 days of
readings in June, 20 keep 13 and 64 keep 4.4. So with 64 panels, home below zero may miss its count of a week for a
few days, once. Days would be lost only after more than 3 years, and no board is that old. An older version over USB
reads the older records, and skips the newer ones.

**A backup** is `esptool read-flash 0x198000 0xF8000 history.bin`; `write-flash 0x198000` puts it back, also on
another board. Over the network, `/export/hours.csv` and `/export/panel-days.csv` have everything kept for years.

### On the SD card

The card is a copy, never the history: `CardCopy` asks the store for the readings after the newest one on the card. So a
card that was away, is new or was full for a while needs no case of its own, and nothing that happens to a card can
touch the flash or stop a poll.

```
solar/2026/2026-12-25.csv          a row for each panel's reading, then always solar, home and grid
solar/events.csv                   board started, no reading, PVS answers again
solar/replay/2026/2026-12-25.json  "panels" and "frames" of /api/timelapse, once the day is over for 3 hours
```

- **Where it left off.** After each start and each new card, `find_copied()` looks for the newest day's file and in its
  last 12 KB for the last row called `grid`. That row ends every reading, so what comes after it was cut off by a power
  cut and is removed. `unix_time` in it says when the reading was polled; the local times of the last hour in autumn
  come twice.
- **A file without such a row** near its end, or with a time more than 2 days from its own day there, was changed by a
  person. It is renamed to `.old` and the day written again.
- **Replays** are written as `replay/new.json` and then renamed, so one that has its name is whole. The web server sends
  the file as it is, after the date, the neighbours and the scale of now. "scale" comes before "panels" there. A day in
  between that the card lacks has no frames.
- **Readings dropped** because the clock had been wrong stay on the card. The next ones are added behind them.
- **Reading and writing** share one lock in `SdCard`, so a card is never unmounted while a browser gets a file from it.
- **States:** `/api/now` has "card" only with a card reader: `saving`, `starting`, or for Home's warning `missing`,
  `format` (no FAT file system), `full` (under 1 MB left) or `failing`. After any error the card is mounted anew.
- **4 MHz**, a fifth of what cards can do, because jumper wires carry it safely. 11 days of 48 panels, 7 MB, take under a
  minute in the emulator.

`tests/test_card_copy.cpp` cuts the power at every change of a card in turn: after the next start all files are the same
as without the cut. In the emulator, which has an SD host instead of SPI, a card image got the same files after seven
hard stops while it was written.

## 3. Memory

Measured on the emulated classic ESP32 (the smallest one: 520 KB RAM, no PSRAM), with the real Wi-Fi driver, mDNS,
the stacks above, a static block as big as all of solar_core, a poll of 48 panels over TLS every few
seconds, and whole page loads by several browsers at once:

| Free heap | Bytes |
| --- | --- |
| at rest | 140,000 to 152,000, largest block 110,592 |
| lowest, 1 browser and polls | 96,708 |
| lowest, 4 browsers and polls | 80,820; largest block never below 69,632 |
| lowest, 8 browsers and polls | 68,232; largest block never below 65,536 |

No allocation failed. The buffer for the roof drawing and the state of a replay came later and take 11,264 bytes off each
of these numbers. One TLS request needs 20 to 22 KB for its short life, which these numbers include. What is left is the
reserve for slow radio links, where more Wi-Fi buffers wait: at most 26 KB for sending and 51 KB for receiving. Eight
browsers loading at once is more than the board serves well: one of 600 requests timed out after 30 s.

| solar_core, static (sizes from the ESP32's compiler) | Bytes |
| --- | --- |
| `HistoryStore`, with 10.9 KB of `EnergyEngine` and 10.0 KB of scratch records | 28,584 |
| `Readings`, what one poll gathers | 7,224 |
| `Dashboard` with 5.0 KB for a replay, `Sessions`, `RoofFlash`, the buffer for bodies | 15,257 |
| `Updater`, mostly the address it asks for | 2,116 |
| `PvsClient`, `Logger`, `LiveFeed`, `PvsWorker`, `Settings` | 1,634 |
| **All** | **54,815** |

Each browser connection may hold 2,880 bytes that are on their way (`CONFIG_LWIP_TCP_SND_BUF_DEFAULT`), half of
ESP-IDF's default.

**An SD card** takes 16 KB more at rest: 5 KB to write replays, 6 KB of stack, and the file system. With it and 4
browsers the lowest was 99,764 bytes, and 117,068 without it in the same test. Less the 57 KB for Wi-Fi, that is 43 KB:
under the 60 that should stay free (section 8), so a real board with a card and slow phones is the first thing to watch.
The card task had 2,600 of its 6,144 bytes left.

**An update** takes up to 50 KB more than at rest, because a website may send a file in pieces of 16 KB. The lowest in the
emulator was 100,620 bytes with one browser and 82,536 with 4 that loaded pages without a pause. Less the 57 KB for
Wi-Fi, that is 25 KB, and a card takes 17 of them: also something to watch on a real board. No allocation failed. If one
does, the update stops, nothing has changed, and the button can be pressed again. One browser got its answers within 0.4
to 0.9 s meanwhile, and 3.8 s at the most. With 4 at once some requests took over 30 s in the emulator.
Those numbers are with the pretend GitHub of `tools/update_test.py`. The real one and its file server left 120,576 bytes.

With a display, a card and 57 KB taken away in the place of the Wi-Fi, an update left 24 to 29 KB without a browser. With
4 that loaded pages it left 3 to 19 KB. At 3 KB the network driver had no room for 37 frames, which were sent again. The
board went on and the update ended as it should, but it can fail there. So the README says to close the other dashboards.

**A pull from PG&E** takes 51 KB at its height, when a connection checks the certificates: 20 KB for the client, 4 KB for
a header and the rest for TLS. While PG&E waits for a code it is 22 KB, for 10 minutes at most. With an SD card, 4 browsers
that loaded the dashboard and 57 KB taken away in the place of the Wi-Fi, the lowest was 34 KB, the largest block 27 KB,
and no allocation failed. In one of two such runs a pull was refused (section 9). The PVS task had 3,564 bytes of its stack left.
A pull and page loads slow each other down. In the emulator, on a busy computer, 4 browsers took 30 s for a page instead
of 15, 13 of 660 requests went over 30 s instead of 9, and the pull took 94 to 108 s instead of 46 to 54.

**A display** takes 7 KB more at rest: 5 KB of stack, and 1.7 KB for a strip of the picture and its colors. Without one
nothing is created. The lowest free heap with 4 browsers differs a lot from run to run, because it depends on how many
answers are on their way at the same moment:

| Display | SD card | Free at rest | Lowest |
| --- | --- | --- | --- |
| | | 159,000 | 110,152 to 126,700 in 5 runs |
| yes | | 152,000 | 82,564 to 118,920 in 6 runs |
| | yes | 143,000 | 98,696 to 101,860 in 4 runs |
| yes | yes | 136,000 | 86,132 to 97,328 in 4 runs |

In a longer test, 4 runs each, it was 92,428 to 108,148 bytes without a display and 78,380 to 108,988 with one. So 4
browsers at once can take a board with Wi-Fi well under the 60 KB that should stay free, even without a display or a
card. No allocation failed in any of these runs, but the emulator's Ethernet can't show what Wi-Fi does then. Less the
57 KB for Wi-Fi, a display with a card left 28 KB at the worst, and the real driver of the display, which the emulator
can't run, takes an estimated 1 KB of that. So the README advises against both on a classic ESP32. The setup page allows
them, because most of the time nobody has the dashboard open. An ESP32-S3 has 91 KB more at rest.

The display task runs below all others, so drawing waits for them. In the longer test 22 of 1,000 requests took over 5 s
with a display and 32 without one, which is the emulator's own doing (section 6). The task had 2,392 (esp32), 2,208
(esp32s3) and 2,584 (esp32c3) of its 5,120 bytes of stack left.

Nothing grows with the length of the history or a reply, and solar_core allocates nothing. **Stack** is what to watch:

- The web task had 3,908 (esp32), 3,692 (esp32s3) and 4,312 (esp32c3) of its 10,240 bytes left after `web_test.py`, with
  sign-in, and 64 panels that all have a chosen number. At least 1.5 KB must stay free. `Out` alone takes 1.0 KB, so
  there must never be two at a time: `send_json_error` works without one. `/api/panels` takes the most, because it reads
  the chosen numbers from the roof drawing: `RoofReader` writes them into its caller's list instead of keeping its own.
  A replay keeps its 80 bytes for each panel in the `Dashboard`. The card task has no drawing, so it never reads one.
- No function there keeps a `ReadingRecord` (2.7 KB) or `DayRecord` (1.6 KB) of its own: use the store's.
- The PVS task had 1,912 of its 10,240 bytes left on the esp32 after connection tests, which take the most; 3,668 after
  updates, and 3,732 with polls only. The esp32s3 and esp32c3 had 2,836 and 2,444 in an older version, when the esp32 had
  2,564.

`/api/panels/<sn>` and the seven-day average need two passes over the same records (first the peak or the
count, then the values) where JSON puts a sum before its parts. That is cheaper than a buffer.

**Flash.** The app is about 1,229 KB (esp32), 1,224 (esp32s3), 1,292 (esp32c3) and 1,382 KB (esp32c6) of 1,472. About
90 of them are for the SD card, 40 for the check against PG&E and 25 for the display. What doesn't fit there cannot be
installed by the button.

## 4. Numbers as Python prints them

`json_number(n, decimals)` prints `n / 10^decimals` from the whole number: strip trailing zeros but keep
one decimal (`3.0`); below 0.0001 use Python's exponent form (`5e-05`, `1.2e-05`); zero is `0.0`. Watts are
the same whole number with 3 decimals instead of 6. Compared with `json.dumps(round(x, 6))` for 1.4 million
values up to 10^9: no difference. Three places where Python has its own type:

- `power_w` is the integer `0` for a panel that isn't reporting, else a decimal number.
- Sums of nothing (`total_power_w`, `today_kwh` of `/api/panels`) are `0.0`.
- `energy_mix` is an integer, rounded half to even (`percent()`).

Members come in Python's order, with `", "` and `": "`.

## 5. The PVS side

- **Requests.** `request_allowed()` is checked by the firmware's connection code itself, before a connection is
  opened: a plain GET of the login or of variables by name. There is no function that sends anything else.
- **Session.** Every poll starts with a new login, so the serial is checked each time, not only when a session
  has ended. The session id goes back to the PVS in a header line; one with a character that could end that line
  is refused.
- **Password.** Only `PvsClient::login()` builds the header with it, and it asks for the serial number itself just
  before. A search asks for serial numbers only. A device that pretends to be the PVS would have to know the last
  five characters of the serial, which are the password. The PVS's certificate vouches for nothing, so somebody who
  controls the home network could still listen in between, as with the Python app.
- **Encryption.** ESP-IDF 6 offers TLS 1.2 with ECDHE only. A PVS that has only the older RSA or DHE key exchange could
  not be read; that is unknown until a board meets a real one. The way out would be ESP-IDF 5.5, which has both.
- **When.** As the Python app: 45 s after each 5-minute mark, again after 1, 2 and 5 minutes, a search after 3
  minutes of failures, live readings at most every 4 s while someone has Home open.
- **Search.** 4 addresses at a time, half a second each: a home network of 254 takes 32 s, the most (1024) 2 minutes.
  The addresses that answer on port 443 are asked for their serial one after the other.
- **Clock.** The chip's clock starts in 1970 after a power cut and goes on through a restart, so it counts as set
  when it is later than the firmware's build. Internet time first. Without it, the PVS's own time sets an unset clock, and
  corrects one that has had no internet time for a day and is over 30 s off. Never to a time before the firmware was
  built, and never to one more than 10 minutes before the newest stored reading: then the PVS's clock may be the wrong
  one. An unset clock stays unset in that case, and the board waits for internet time.
- **Readings from the future** (over 10 minutes) mean that the clock was wrong when they were stored, or is now. They are
  dropped only when internet time came within the last day and the PVS's time agrees with it: two clocks that know nothing
  of each other. The PVS alone is not enough, because the board's clock may have been set from it. Until then every poll
  fails and says why. So a wrong PVS clock cannot delete good history.

## 6. The firmware (`main/`)

**Start.** Watch, settings from NVS, then one of two modes. They share the web server, never the sites:

| | Normal | Setup |
| --- | --- | --- |
| When | settings are complete | they aren't, or BOOT was held for 5 s |
| Network | the home's Wi-Fi, as `solar-monitor.local` | its own: "Solar Monitor setup", password `solarpanels`, 2 phones at most |
| Answers | `Dashboard` | `SetupSite` |
| Also runs | history, PVS task, internet time | a DNS server that answers every name with the board's address, so that phones open the page |
| Ends | | settings saved, or 10 minutes without a request when settings are complete: restart |

- BOOT is GPIO 0 on the esp32 and esp32s3, GPIO 9 on the others. It counts only after it was seen released once,
  because some boards (and the emulator) always read "pressed". It is read while the board runs; held during a
  reset it would start the chip's own loader. The wish for setup mode is kept in RTC memory over the restart, so
  after a power cut the board is in normal mode.
- A lost home network never opens the setup network: anyone could cause that.
- The Wi-Fi names for the setup page are scanned once, before the board's own network starts.
- The setup password is the same for every board. With WPA3 it still encrypts each phone's traffic, so nobody
  nearby can read the passwords that are typed in. A phone that has only WPA2 can be overheard by anyone in range who
  knows the setup password.
- The board runs from a USB charger, so its radio never sleeps: power saving slows the dashboard.
- Saving makes a new secret for the dashboard's cookies, so it signs everybody out.
- NVS is erased only when saving settings fails otherwise, never at the start. The roof drawing is put back then.
- `HistoryStore::open()` runs before the other tasks start. With a full partition the emulated board is ready 0.4 s
  later than with an empty one.

**The SD card** is on only when its pins are in the settings. Pins that the flash or the BOOT button uses are refused on
the setup page and ignored at the start: driving those would keep the board from starting.

**The display** (`display.hpp`, `screen.hpp`, `canvas.hpp`) is on only when it is chosen on the setup page. It shows
what `/api/now` has, from the same history, and never asks the PVS itself.

- **Old numbers never look current.** Without the right time (after a power cut, until the internet or the PVS gives it)
  or without any reading it says that it waits for one, and shows the board's address. Like the page, it is offline when
  the last reading is over 20 minutes old. Home below zero keeps its minus sign.
- **Strips.** A whole picture for 320 x 240 pixels would take 150 KB. So each dot of the picture is 2 x 2 pixels, and
  `draw_screen()` runs once for every 4 rows of dots: drawing outside them does nothing. That takes 640 bytes, and 640
  more for the line that is being sent.
- **The pictures are text** (`pictures.hpp`, and the letters in `canvas.cpp`): one letter of `Color` for each dot, so
  that a change can be read in a pull request. They were drawn for this project and have its license. A `Palette` gives
  each letter its color for noon, a low sun, the night, and grayed while offline.
- **One short start sequence** for all displays (`start_display()`). The ILI9341 also gets the voltages and gamma curves
  that every library sends, because its data sheet leaves open how it starts without them. An ST7789 must not get them,
  because those commands mean something else there. One that some libraries send to an ILI9341 inverts an ST7789, which
  explains the advice that a Cheap Yellow Display with two USB sockets needs inverted colors. Started as an ST7789 it
  doesn't.
- **Red and blue.** Many libraries set the ST7789 to blue first and then turn that around again with its command 0xC0.
  This firmware does neither, which gives the same colors.
- **The choice of colors on the setup page** is there because boards with the same name come with different glass, and a
  controller can't be asked which one it has.
- **A board is in the list** only when at least two independent sources agree on its pins, size and offsets, the maker's
  among them where there is one. A test checks that the picture lands on the glass.
- **SPI.** The display has SPI3 on the esp32 and esp32s3, and the card SPI2. The esp32c3 and esp32c6 have only SPI2, and
  two drivers with different pins can't share it, so the setup page refuses both together there. At 20 MHz a picture of
  320 x 240 takes about 65 ms, and the task sleeps meanwhile.
- **The emulator has its own panel** (`panel_qemu.cpp`): its SPI never finishes the first transfer of the real driver.
  Its panel is a picture in memory. To see it, run QEMU with `-display sdl` and use `screendump` in its monitor.
- **Light.** It goes on after the first picture was sent, so the noise in a display's memory at the start never shows.
  At night it has a tenth of its brightness. Sunrise and sunset are those of California, but it stays day while the
  panels make power.

**The roof drawing** (`roof.hpp`, `RoofFlash`) says where each panel is on the roof, and can have the order of their
numbers. The page makes, reads and draws it; the board checks it, keeps it and takes only the numbers from it.

- `check_roof()` accepts exactly what `solar_monitor/roof.py` does, and the text is stored as it came, so both servers
  send back the same bytes. It goes through the text once, without copying: names and serials are compared where they
  are, and numbers digit by digit, because the nearest float of 100.00000000000000000001 is 100.
- It is one value of up to 8 KB in NVS, beside the settings. Saving those, or an update, leaves it alone. NVS keeps the
  old value until the new one is complete, so a power cut loses the change at most.
- Nothing is written when the same drawing comes again. NVS does that by itself only for values that fit into one flash
  sector: for longer ones it compares wrongly and writes them again. So `RoofFlash` compares first, with a copy on the
  heap for that moment.
- A GET has no body, so the drawing is read into the buffer for the bodies of requests. That buffer is 8 KB, where
  2 KB were enough before.

**Restarts** (`watch::require`), because nobody is there to do it:

| When | For |
| --- | --- |
| no address on the home network | 30 minutes |
| no poll was started (`PvsWorker::stuck`) | 25 minutes |
| the largest free block of memory is below 20 KB | 5 minutes |
| the web server's task does nothing at all | 3 minutes |
| a step of the PVS task hangs (the chip's own watchdog; `Transport` feeds it at each network step) | 1 minute |
| a new version has not proved itself | 4 minutes after its start |

**Web server.** 11 browser connections and 9 other sockets, of which the search for the PVS uses up to 4 at a time.
Every answer closes its connection, and one that was never used is closed after 10 s: browsers open some in advance,
and each holds a socket that somebody else needs. The other 9 sockets: 3 of the web server itself, 2 for DNS and
internet time, 4 for the PVS.

- Browsers ask over 6 connections each, and 8 can wait beside the one being answered. With 4 browsers at once some are
  turned away and ask again: computers and phones after a second, the emulator's network after 6, 18 and 42 s. So in the
  emulator about 2 in 100 requests take over 5 s, and once in a while one goes over the 30 s that `load_test.py` waits.
  24 waiting places end that, but then the lowest free heap is 106 KB instead of 129. The emulator also loses packets:
  1 or 2 in 1,000 requests come in so late that their connection is closed as unused, which `load_test.py` reports too.
- The status line and all headers go out as one piece, so a short answer takes two packets, not fifteen.
- `Response` stops after 15 s per answer, for CSV per day, and a request must have arrived 15 s after its first byte. A
  network step that is under way then may take 5 s more. For the connection test, which runs on the PVS task, the 15 s
  are for each piece of the answer.
- One task means that a long answer holds up the others: the panels' CSV of 11 years with 48 panels is 8.4 MB and
  takes 26 s in the emulator. A browser that took 4 minutes for it got the whole file, and the polls went on. The PVS
  task has the higher priority, so that a poll does not wait for the export.
- A replay is 69 KB for 20 panels in June and up to 160 KB for 48. In the emulator, with a full history, those 160 KB take
  1.2 s. The lock is held for 0.25 s at the start and about 5 ms for each frame.
- For the test, hand the request over with `httpd_req_async_handler_begin`. The sweep for unused connections
  must leave that socket alone, and the handler must not "fail" then, which would close it.

**Logs** never show a password or a whole serial number (`masked_serial`).

### Updates

The button works as in the Python app, with the same page, the same `/api/update` and the same words. `Updater`
decides, `FirmwareSlots` is ESP-IDF's side of it. There are two places for the program, `app0` and `app1`. One runs,
the other one takes the update, so the old version stays whole until the new one has proved itself.

1. **Check**, only when somebody presses the button: GitHub redirects `/releases/latest` to the page of the newest
   release, which ends in its version. Drafts are never found.
2. **Download**, on the PVS task, so polls wait meanwhile; the dashboard goes on. 10 minutes at most. A PG&E sign-in that
   waits for a code ends first, because both together need too much memory. The file is the
   one for the USB cable. Its partition table must be the same as the board's, since an update can't change that one,
   and it must have the version that its address says. What lies behind `0x10000` in it goes to the other place as it
   comes.
3. **Test.** ESP-IDF checks the program's form, checksum, hash and chip. Only then does it note in `otadata` that the
   next start tries the other place. Until here, a fault or a power cut has changed nothing.
4. **Restart**, 3 s later, so that the page sees how far it got.
5. **Proof.** The new version stays once it has run for 2 minutes, is on the home network, and its web server's task
   is alive. After 4 minutes without that it restarts. Until the proof `/api/update`
   says "restart", so the page doesn't call the update done too early. Any restart before the proof, also by a crash
   or a power cut, makes the bootloader start the old version again. Neither the PVS nor the internet is needed for
   the proof, because their faults are not the new version's.

GitHub answers with redirects to another server. The updater follows up to 5, to `https://` only, and `Internet`
checks the certificate of each. "last" in `/api/update` comes from the other place: an older version there means that
the update worked, and one that the bootloader gave up means that it did not.

| What goes wrong | Then |
| --- | --- |
| no internet, GitHub does not answer, a certificate that is wrong or out of date | nothing has changed, and the page says so |
| a short file, a wrong bit, another chip or version | the same |
| another partition table | the same, and the page asks for the USB cable |
| power cut during the download | the old version runs; press the button again |
| the new version crashes, or finds no network, within its first minutes | the old version is back |
| it breaks only later | the USB cable. The history stays |

**What the proof does not see:** a web server that answers every page with an error, and a crash that comes only after
the proof, such as at the first change of day. And if the power goes in the one millisecond in which the bootloader
notes that a version is on trial, and that version is also one that crashes, then there is no way back but the USB
cable.

**Trust.** An update is as safe as the Python app's: HTTPS with a checked certificate, and this project's GitHub
account. There is no signature. A key that GitHub's own computers use to sign would add nothing, as whoever has the
account has the key too, and a key that only one person holds would leave every board without updates if it got lost.
**Immutable releases** must be on in the repository's settings, or a file could be swapped later without a trace.

### What can change what

- Anyone on the home network, when sign-in is off: read the dashboard, start a connection test or a pull from PG&E, change
  the roof drawing, and install the newest release, never another one. Nothing else: the only POST addresses are `/login`,
  `/logout`, `/api/check`, `/api/roof`, `/api/pge/sync`, `/api/pge/mfa`, `/api/update/check` and `/api/update/install`, and
  none of them writes a setting or the history. Somebody who means harm could wear out the 8 sectors of NVS by saving
  drawings without end, or have PG&E send codes; sign-in prevents that.
- Settings: only with the board in hand (BOOT, or USB), and on its own network. Whoever is in range at that
  moment and knows the password from the manual could fill in the form first.
- A device on the home network that means harm can keep the web server busy with requests that never end, 20 s for each.
  Others then wait for the dashboard, but the polls go on and the board does not restart.
- A web page elsewhere: nothing. Host names other than an IP address, `localhost` or `.local` are refused, and a
  POST must come from the board's own page.
- Sign-in cookies have an end that is part of their signature. One that ends more than 7 days from now is refused too:
  while the clock is not set the board thinks it is 1970, and cookies that ended long ago would count again. Signing in
  works meanwhile, but only until the clock is set.
- Whoever holds the board can read the Wi-Fi password, the serial, the dashboard's username and password and the login for
  pge.com from its flash. `esptool erase-flash` before giving it away.

## 7. The build

`build.sh` runs ESP-IDF v6.1.1 in Docker, pinned by its digest. The repository is mounted read-only; a build writes only
`dist/`, `managed_components/` and its cache volume.

- **One file from address 0** holds the bootloader, the partition table and the app, with the gaps filled. It is for the
  USB cable and for the Update button. The settings (`nvs`), the crash report and the history come after the app, so an
  update over USB leaves them alone. `otadata` lies in a gap, so after the cable the program that was just written runs.
- **`partitions.csv` must not change**: an update by button can't change it, and the offsets are where the data is. The
  two places for the program, 32 KB of settings, 64 KB for a crash report and 992 KB of history fill the 4 MB.
- **A release** has the four files that GitHub Actions built for its commit, and the licenses of what is in them, which
  the build collects from ESP-IDF. `release.yml` drafts it when the tag comes. The steps, in this order:
  1. Set the new version in `solar_monitor/__init__.py` and `pyproject.toml`, push, and wait until GitHub Actions has
     passed for that commit.
  2. Only then push the tag `vX.Y.Z`. From that moment the Python app's git installs update, as they look at the tags.
     Docker installs and the boards look at the newest published release, so finish the next steps soon.
  3. Wait for the Release run. If the tag came before step 1 had passed, it fails and makes no draft: run it again.
  4. Check that the draft has the four `.bin` files and the license file, and write its notes. They must name any
     Python package that is new, as `docs/maintenance.md` sends users there.
  5. Publish the draft, and leave immutable releases on.
- ESP-IDF applies `sdkconfig.defaults` only to a new `sdkconfig`. The build keeps a checksum of the defaults and starts
  over when they change, or when the project is in another folder.
- The one managed component (mDNS) has a pinned version, so ESP-IDF's lock file stays in the build folder: there would
  be one per chip that only repeats it.
- The firmware has the version number of the Python app, whose dashboard files it contains, compressed.

Why `sdkconfig.defaults` differs from ESP-IDF's own:

| Setting | Reason |
| --- | --- |
| TLS: client only, 16 KB to receive, dynamic buffers | the PVS may send full 16 KB records; the buffer exists only while one is read |
| the 38 common certificate authorities, and dates checked | for websites (`https::Internet`). The PVS's own certificate vouches for nothing, so that connection does not check it |
| no IPv6 | the PVS and the search need IPv4 only |
| 20 sockets, 8 connections waiting | 11 for browsers and 9 others. The queue must not be smaller than the web server's backlog: lwIP resets connections that have no room |
| 32 TCP connections, short times for closed ones | every answer closes its connection |
| 2,880 bytes to send per connection, 16 Wi-Fi buffers to send | both half of the usual: a few slow phones can hold 26 KB at most. The 32 for receiving stay, clearly more than browser connections and backlog together (19) |
| 2 KB of request headers | phones send the cookies of other pages at the same address |
| mDNS: one service, no console | only the name is announced |
| restart after a crash or hang, report in flash | nobody is there to do it |
| rollback in the bootloader | a new version that doesn't work goes back (section 6) |
| assertions without their text | 60 KB less on the esp32c6. They still stop the board, and the crash report says where |

The emulator's settings (`sdkconfig.qemu*`) use Ethernet instead of Wi-Fi and add `/probe`, which reports memory. It gets
16 Ethernet buffers, as it drops frames under load with 4. mDNS must not name the Wi-Fi interfaces: that alone links the
Wi-Fi driver, whose calibration never ends on the emulated esp32c3. The emulated esp32s3 has no USB console, and waiting
for its clock hangs the start. The emulated esp32s3 and esp32c3 also show old contents of mapped flash after a write, so
there `HistoryFlash` maps the partition again each time.

## 8. The tests

| Test | Checks |
| --- | --- |
| `make -j test host headers` in `components/solar_core` | each source file by itself, with ASan and UBSan; every fixture of `solar_monitor/dev/fixtures` cut in two at every byte; random bytes for every decoder; power cuts; that each header compiles alone; the display's pictures in every state and size |
| `tools/compare_energy.py` | the energy math against the Python app's (section 1) |
| `tools/contract_test.py` | every answer against the Python app's (below) |
| `tools/web_test.py` | a running board against the Python app's web server: every method at every address, headers, host names, files, roof drawings; a request that never ends, connections without a request |
| `tools/load_test.py` | a running board with several browsers at once |
| `tools/update_test.py` | the Update button in the emulator, with a pretend GitHub: bad files, a wrong certificate, a version that crashes, one that never proves itself, a power cut before the proof, and one that works |

GitHub Actions runs the first three and builds the firmware for all four chips. The next two need the emulator
(`./build.sh qemu`) or a board, and the last one is `./build.sh update-test`. The number to watch in the load test is
the lowest free heap with 4 browsers: 92 to 127 KB on the emulator's Ethernet, without a display or a card. Wi-Fi takes
about 57 KB more, and at least 60 KB should stay free.

**The pictures of the display** (`test_screen.cpp`) are checked three ways: every word and number must be there as a
whole with free space around it; the picture must be the same in strips and as a whole; and checksums say which part of
which picture changed. The test then saves that picture in `build/` for looking at it.

**The contract test** makes one history, gives it to the Python app and to `tests/host` (all of solar_core over a
simulated flash, with the commands that `host.cpp` lists on stdin), asks both for every address at the same moments
(every period, and the replay of every day), and compares the JSON: same members, same order, same types, kWh and
panel watts within the rounding that the table in section 1 allows at that place, everything else equal. Roof drawings
must come back as the same text. It clears the Python app's `api.scales._scale_cache` before each question, because
the board works the scales out every time. At the end of each case the board restarts and must give every answer
again, byte for byte. Where the table in section 1 says that the answers differ, it checks for the board's own.

1. **Normal days**: June and December, 20 and 48 panels; every range, previous and next; each hour of one day.
2. **Night**: resting, no new panel readings, panel values from the evening; sunrise with panels waking one by one.
3. **New install**: nothing yet; first poll failed (offline); one reading; a panel's first reading; first day, week, month.
4. **Outages**: a 20-minute restart; 6 hours; over midnight; 4 days, with panels that stopped on different days.
5. **Offline now**: 19, 21 minutes and 25 hours after the last reading.
6. **Daylight saving**: both changes, each with an outage across the change; the 23- and 25-hour day charts.
7. **Resets**: solar, home and grid counters each alone and together; at 3:00 and 23:58; one panel's; a counter that
   started over and later passes nine tenths of its old value.
8. **Bad reads**: 1, 3, 7 and 24 in a row, zero or tiny; solar only, home only, all; across midnight; as
   the very first reading, also of a nearly new counter; still going on when asked; for 3 hours (a reset here);
   one panel's, also ones that climb; a panel's evening reading that comes after its day was written.
9. **Missing values**: `nan` for each site value in turn; solar meter only (no home, no grid); a panel's day
   without any energy value.
10. **Change of source**: live data to meters and back, with and without an outage of 2 days.
11. **Panels**: dead for 1, 23, 25, 47 and 49 h; producing 0 for 24 h of sun (red) and just less; replaced
    (number passes on after 24 h, not before); added; two replaced at once; 48 panels, 16 replaced; red
    again only after more sun when few readings were kept over a restart; one whose readings come 5 minutes, 15 minutes or
    over 3 hours late.
12. **Home below zero**: now, this week only, 6 days 23 hours ago, 8 days ago.
13. **Scales**: the floor of a new install; best hour in an estimated hour; best day 730 and 731 days ago.
14. **Numbers**: values below 0.0001, whole numbers, 6 decimals, counters above 100,000 kWh.
15. **Power cuts**: at every write and erase of a day with a change of day, bad reads and a new panel, then
    the same answers as without the cut, at most one reading short.
16. **Full rings**: 13 years of days; the first day moves on, answers stay right; how far back days can be replayed.
17. **Settings**: another time zone (no hour counted twice), another PVS address, sign-in on.
18. **Web**: every status code and header of `tests/test_web.py` and `test_auth.py` that applies; no method at any address
    writes to the flash. Roof drawings: the same valid and invalid ones to both, the panel numbers they give, 3,000 more
    changed at random, kept over a restart, and the only thing that is written. The Update button: the same status
    and texts in each of its steps.
19. **PG&E**: each step of a sign-in with a code, in an order that fits and in others; the daily pull, the pause after two
    rejections, also over a restart; two months of both meters with outages, a clock change, a sensor that reads backwards
    and hours that PG&E lacks. Both sides use the same pretend PG&E (`tools/practice_pge.py`). `tools/pge_try.py` reads
    the same hours, and its report has nothing secret or personal.

## 9. The check against PG&E

**Nobody has run this against the real PG&E yet.** PG&E has no official way in for programs. The Python app uses the
package opower 0.25.1, which does what a browser does, and `PgeClient` does the same for a PG&E home: the same requests
in the same order, and the same rules for what comes back. `tools/pge_try.py` runs it on a computer, where Python makes the
connections. So it can't tell whether PG&E treats the board's own TLS differently.

| | Does |
| --- | --- |
| `PgeClient` | one sign-in, and the readings of one electric account |
| `JsonReader` | takes a reply of any length apart while it arrives: each value, with the path to it |
| `PgeReads` | adds readings up into clock hours. The last ones without data are not published yet |
| `PgeHours` | 60 days of hours, 3 bytes each, to 0.1 Wh |
| `PgeSync` | when to pull, the code, and what the dashboard says about it |
| `write_pge_report`, `write_pge_check` | `/api/pge`, and what Home warns about |

- **Where secrets go.** The password goes only to one address that is fixed in the code, and Opower's token only to
  `pge.opower.com`. Cookies go back only to where they came from (RFC 6265). PG&E's pages may lead to another website, as
  they do in a browser, but that one gets neither. What PG&E says to a wrong password is not shown or logged: it could
  have anything in it.
- **Limits.** 3 minutes for each step, 60 s for a request and 45 s of silence in it, 10 pages that lead to the next, 4
  MB for a reply, 4.6 KB of cookies, 16 billing accounts and 8 electric ones. Anything that is longer or has another
  shape ends the pull with a reason, and the next one starts afresh.
- **On the PVS task**, after a poll, so there is never a second TLS connection, and a pull makes at most one poll late.
  Live readings and the connection test wait meanwhile. The web server only leaves a wish in `PgeSync` and answers
  "running"; the page asks again until the state is another one.
- **Memory.** The client is on the heap only during a pull, or while PG&E waits for a code. A pull starts only when 48 KB
  would stay free beside it, 28 of them in one block. Otherwise the daily one tries again after the next poll, and the
  button says so. Each request waits up to 30 s for that, because browsers that load the dashboard need memory too, but
  not for long. An update ends a sign-in that waits for a code.
- **The rules** are those of `solar_monitor/pge_sync.py`: once a day from 6 AM, never a code that nobody asked for, and a
  pause after two rejections in a row. Python ends the pause at a restart, because that is when it reads a corrected
  password. Here another login on the setup page does, and a restart does not.

**Stored in NVS**, beside the settings: the hours (4,328 bytes), what skips the code (1,024) and the status (312), each
only when it changed. Another login erases all three first. If NVS has to be erased as a whole, they are lost and PG&E
wants a new code. NVS has 882 entries of 32 bytes, the eighth page being always free:

| | Entries |
| --- | --- |
| roof drawing of 8 KB | 260 |
| PG&E: hours, login data, status | 185 |
| settings and secret, each as long as it can be | 45 |
| what the Wi-Fi driver keeps | 66 |
| the value that is being replaced stays until the new one is complete: at most the roof | 260 |
| **All** | **816** |

In the emulator, NVS took 110 changes in a random order, with all of this at its largest, without a failure.

**What differs from opower**, apart from what other utilities need:

- It reads one electric account. Without an account number on the setup page it takes the first one and looks no further.
- The separate registers for bought and sold are asked for only where the last hours have no data, because only there can
  they change an hour: they tell a real zero from a missing one.
- A reading whose time doesn't say how far it is from UTC is refused. So is a login page that leads outside of pge.com.
- Opower's "401" starts the pull over once.
- A reply with unknown kinds of meters is fine as long as it has an electric one. opower fails then.

Both were run against the same pretend PG&E. In 400 random homes every hour was the same. Of 686 good and broken replies,
651 had the same result. In the other 35 opower asked again after a connection was closed, where the board waits for its
next pull, or it gave up on a broken reply that the board can do without, or a failed request for the registers left one
of the two without up to 5 hours, or the test made times that end before they start, which only the board refuses.
