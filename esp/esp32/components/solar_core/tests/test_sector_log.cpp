#include <string>

#include "expect.hpp"
#include "sim_flash.hpp"
#include "solar/sector_log.hpp"

using namespace solar;

namespace {

constexpr uint32_t kFirst = 1;
constexpr uint32_t kSectors = 4;

struct Log : SectorLog {
    explicit Log(SimFlash& flash) : SectorLog(flash, LogKind::kReadings, 1) { open(kFirst, kSectors); }
};

/// Record number n: its number, repeated to a length that varies.
std::string payload(int number) {
    std::string text;
    while (static_cast<int>(text.size()) < 300 + number % 7 * 100) text += std::to_string(number) + ",";
    return text;
}

bool append(SectorLog& log, int number) {
    const std::string text = payload(number);
    return log.append(static_cast<uint32_t>(number), text.data(), text.size());
}

int number_of(const SectorLog::Record& record) {
    const std::string text(reinterpret_cast<const char*>(record.payload), record.size);
    const int number = std::stoi(text);
    EXPECT(text == payload(number));
    return number;
}

std::vector<int> numbers(const SectorLog& log) {
    std::vector<int> found;
    SectorLog::Record record;
    for (bool more = log.first(record); more; more = log.next(record)) found.push_back(number_of(record));
    return found;
}

/// The numbers go up one by one and end with `last`.
void expect_run(const std::vector<int>& found, int last) {
    EXPECT(!found.empty() && found.back() == last);
    for (size_t i = 1; i < found.size(); ++i) EXPECT(found[i] == found[i - 1] + 1);
}

void test_crc() {
    EXPECT(crc32("123456789", 9) == 0xCBF43926);
    EXPECT(crc32("6789", 4, crc32("12345", 5)) == 0xCBF43926);
}

void test_ring() {
    SimFlash flash(kSectors + 2);
    Log log(flash);
    EXPECT(numbers(log).empty());
    for (int i = 1; i <= 100; ++i) {
        EXPECT(append(log, i));
        expect_run(numbers(log), i);
        expect_run(numbers(Log(flash)), i);
    }
    EXPECT(numbers(log).size() >= 3 * 4);
    for (size_t i = 0; i < kSectorBytes; ++i) {
        EXPECT(flash.data()[i] == 0xFF && flash.data()[(kFirst + kSectors) * kSectorBytes + i] == 0xFF);
    }
}

void test_sizes() {
    SimFlash flash(kSectors + 1);
    Log log(flash);
    const std::string largest(SectorLog::kMaxPayload, 'x');
    EXPECT(!log.fits(1));
    EXPECT(log.append(1, largest.data(), largest.size()));
    EXPECT(!log.fits(1));
    EXPECT(log.append(2, "a", 1) && log.fits(SectorLog::kMaxPayload - 12) &&
           !log.fits(SectorLog::kMaxPayload - 11));
    SectorLog::Record record;
    EXPECT(log.first(record) && record.size == largest.size() && record.first_in_sector);
    EXPECT(log.next(record) && record.size == 1 && record.first_in_sector && !log.next(record));
}

void test_seek() {
    SimFlash flash(kSectors + 1);
    Log log(flash);
    SectorLog::Record record;
    EXPECT(!log.seek(5, record));
    for (int i = 10; i < 30; ++i) EXPECT(append(log, i));
    const int oldest = numbers(log).front();
    EXPECT(log.seek(0, record) && number_of(record) == oldest);
    for (int time = oldest; time < 40; ++time) {
        EXPECT(log.seek(static_cast<uint32_t>(time), record) && record.first_in_sector);
        EXPECT(number_of(record) <= time);
        const uint32_t sequence = record.sequence;
        bool more = true;
        while (more && record.sequence == sequence) more = log.next(record);
        EXPECT(!more || number_of(record) > time);
    }
}

void test_withdraw() {
    for (int from = 14; from <= 20; ++from) {
        SimFlash flash(kSectors + 1);
        Log log(flash);
        for (int i = 10; i <= 20; ++i) EXPECT(append(log, i));
        SectorLog::Record record;
        EXPECT(log.first(record));
        for (int i = 10; i < from; ++i) EXPECT(log.next(record));
        EXPECT(log.withdraw_from(record));
        expect_run(numbers(log), from - 1);
        Log reopened(flash);
        for (int i = from; i < from + 10; ++i) {
            EXPECT(append(reopened, i));
            expect_run(numbers(Log(flash)), i);
        }
    }
}

void test_other_version() {
    SimFlash flash(kSectors + 1);
    Log old(flash);
    EXPECT(append(old, 1));
    SectorLog newer(flash, LogKind::kReadings, 2);
    newer.open(kFirst, kSectors);
    EXPECT(!newer.fits(1) && append(newer, 2));
    SectorLog::Record record;
    EXPECT(newer.first(record) && record.version == 1);
    EXPECT(newer.next(record) && record.version == 2);
    SectorLog other(flash, LogKind::kDays, 1);
    other.open(kFirst, kSectors);
    EXPECT(!other.first(record));
}

void test_damaged_record() {
    SimFlash flash(kSectors + 1);
    Log log(flash);
    for (int i = 1; i <= 6; ++i) EXPECT(append(log, i));
    SectorLog::Record record;
    EXPECT(log.first(record) && log.next(record));
    flash.bytes()[static_cast<size_t>(record.payload - flash.data())] ^= 1;
    EXPECT(log.first(record) && !record.after_damage);
    EXPECT(log.next(record) && record.after_damage);
    EXPECT(numbers(log) == (std::vector<int>{1, 3, 4, 5, 6}));
}

/// A sector that no longer erases cleanly costs the record that meets it one attempt, and nothing more.
void test_worn_sector() {
    SimFlash flash(kSectors + 1);
    flash.wear((kFirst + 2) * kSectorBytes);
    Log log(flash);
    int refused = 0;
    for (int i = 1; i <= 100; ++i) {
        if (append(log, i)) continue;
        ++refused;
        EXPECT(append(log, i));
    }
    EXPECT(refused > 1 && refused < 20);
    expect_run(numbers(log), 100);
    expect_run(numbers(Log(flash)), 100);
}

/// Cut at every write and erase of 40 records, then going on: only the record being written may be missing.
void test_power_cuts() {
    SimFlash whole(kSectors + 1);
    Log log(whole);
    for (int i = 1; i <= 40; ++i) EXPECT(append(log, i));
    for (int cut = 1; cut <= whole.operations(); ++cut) {
        for (int damage = 0; damage < SimFlash::kDamageKinds; ++damage) {
            SimFlash flash(kSectors + 1);
            flash.cut_at(cut, damage);
            Log first(flash);
            int lost = 1;
            while (append(first, lost)) ++lost;
            EXPECT(!flash.powered());
            flash.power_on();
            Log second(flash);
            std::vector<int> found = numbers(second);
            if (lost > 1 || !found.empty()) expect_run(found, found.back() == lost ? lost : lost - 1);
            for (int i = lost + 1; i <= 45; ++i) EXPECT(append(second, i));
            found = numbers(Log(flash));
            EXPECT(found.back() == 45 && found.size() >= 12);
            for (size_t i = 1; i < found.size(); ++i) {
                EXPECT(found[i] == found[i - 1] + 1 || (found[i] == lost + 1 && found[i - 1] == lost - 1));
            }
        }
    }
}

/// Cut again and again while a record starts a new sector: the other sectors must keep theirs.
void test_repeated_cuts() {
    for (int operation = 1; operation <= 4; ++operation) {
        SimFlash flash(kSectors + 1);
        const std::string large(SectorLog::kMaxPayload, 'x');
        Log log(flash);
        EXPECT(log.append(1, large.data(), large.size()));
        for (int i = 0; i < 20; ++i) {
            flash.cut_at(operation, 2);
            Log again(flash);
            again.append(2, large.data(), large.size());
            EXPECT(!flash.powered());
            flash.power_on();
        }
        SectorLog::Record record;
        EXPECT(Log(flash).first(record) && record.sequence == 1);
    }
}

/// Random bytes, and good sectors with some bytes changed.
void test_garbage() {
    std::minstd_rand random(1);
    SimFlash good(kSectors + 1);
    Log log(good);
    for (int i = 1; i <= 40; ++i) EXPECT(append(log, i));
    for (int round = 0; round < 400; ++round) {
        SimFlash flash(kSectors + 1);
        if (round % 4) flash.bytes() = good.bytes();
        const size_t changes = round % 4 ? round : flash.size();
        for (size_t i = 0; i < changes; ++i) {
            flash.bytes()[random() % flash.size()] = static_cast<uint8_t>(random());
        }
        Log damaged(flash);
        SectorLog::Record record;
        for (bool more = damaged.first(record); more; more = damaged.next(record)) {
            EXPECT(record.payload + record.size <= flash.data() + flash.size());
        }
        EXPECT(append(damaged, 1000) && damaged.seek(UINT32_MAX, record));
    }
}

}

int main() {
    test_crc();
    test_ring();
    test_sizes();
    test_seek();
    test_withdraw();
    test_other_version();
    test_damaged_record();
    test_worn_sector();
    test_power_cuts();
    test_repeated_cuts();
    test_garbage();
}
