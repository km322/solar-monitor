#include <climits>
#include <cmath>
#include <cstdlib>
#include <random>
#include <string>

#include "expect.hpp"
#include "solar/number.hpp"

using namespace solar;

namespace {

void test_parse() {
    EXPECT(parse_micro("17898.560547") == 17'898'560'547);
    EXPECT(parse_micro(" -1.44736\r\n") == -1'447'360);
    EXPECT(parse_micro("+5.") == 5'000'000);
    EXPECT(parse_micro(".5") == 500'000);
    EXPECT(parse_micro("1.5e-3") == 1'500);
    EXPECT(parse_micro("2E+3") == 2'000 * kOne);
    EXPECT(parse_micro("0.0000004") == 0);
    EXPECT(parse_micro("0.0000005") == 1);
    EXPECT(parse_micro("-1.23456789") == -1'234'568);
    EXPECT(parse_micro("0.00000000000000000000000000000000001e35") == kOne);
    EXPECT(parse_micro("1000000000000000000000000000e-27") == kOne);
    EXPECT(parse_micro("0e99999999999") == 0);
    EXPECT(parse_micro("1e-99999999999") == 0);
    EXPECT(parse_micro("1775820600000") == 1'775'820'600'000 * kOne);
    for (const char* text : {"", " ", "nan", "NaN", "inf", "-Infinity", ".", "-", "+-1", "1e", "1e+", "1 2", "0x10",
                             "1.2.3", "5 kW", "1e400", "99999999999999999999"}) {
        EXPECT(!parse_micro(text));
    }
}

void test_divide() {
    EXPECT(divide_rounded(7, 2) == 4);
    EXPECT(divide_rounded(-7, 2) == -3);
    EXPECT(divide_rounded(-8, 3) == -3);
    EXPECT(divide_rounded(-7, 3) == -2);
    EXPECT(divide_rounded(400'000 * 555, 1200) == 185'000);
}

void test_json_numbers() {
    EXPECT(json_number(3 * kOne, 6).view() == "3.0");
    EXPECT(json_number(381'520, 6).view() == "0.38152");
    EXPECT(json_number(-6'860'000, 6).view() == "-6.86");
    EXPECT(json_number(0, 6).view() == "0.0");
    EXPECT(json_number(100, 6).view() == "0.0001");
    EXPECT(json_number(99, 6).view() == "9.9e-05");
    EXPECT(json_number(50, 6).view() == "5e-05");
    EXPECT(json_number(-12, 6).view() == "-1.2e-05");
    EXPECT(json_number(1, 6).view() == "1e-06");
    EXPECT(json_number(381'520, 3).view() == "381.52");
    EXPECT(json_number(565, 1).view() == "56.5");
    EXPECT(json_number(42, 0).view() == "42.0");
    EXPECT(json_number(1'844'674'407'370'956, 6).view() == "1844674407.370956");
    EXPECT(json_number(INT64_MIN, 6).view() == "-9223372036854.775808");
}

void test_shown_numbers() {
    EXPECT(shown_number(12'345'678'901, 2).view() == "12,345.68");
    EXPECT(shown_number(1'234'567 * kOne, 0).view() == "1,234,567");
    EXPECT(shown_number(-4'999, 2).view() == "0.00");
    EXPECT(shown_number(2'675'000, 2).view() == "2.67");
    EXPECT(shown_number(125'000, 2).view() == "0.12");
    EXPECT(shown_number(-375'000, 2).view() == "-0.38");
    EXPECT(shown_number(2'500'000, 0).view() == "2");
}

void test_rounding() {
    EXPECT(python_round(5788, 2, 1) == 579);
    EXPECT(python_round(25, 2, 1) == 2);
    EXPECT(python_round(35, 2, 1) == 3);
    EXPECT(python_round(15, 2, 1) == 1);
    EXPECT(python_round(-35, 2, 1) == -3);
    EXPECT(percent(1 * kOne, 8 * kOne) == 12);
    EXPECT(percent(3 * kOne, 8 * kOne) == 38);
    EXPECT(percent(11'992'030'273, 6'148'970'215) == 195);
    EXPECT(percent(50 * kOne, 1) == INT_MAX && percent(-50 * kOne, 1) == INT_MIN);
}

void test_against_the_c_library() {
    std::mt19937_64 random(1);
    for (int i = 0; i < 300'000; ++i) {
        const int digits = 1 + static_cast<int>(random() % 15);
        const auto limit = static_cast<int64_t>(std::pow(10, digits));
        int64_t value = static_cast<int64_t>(random() % (2 * limit)) - limit;
        if (i % 2) value = value / 5'000 * 5'000;
        const double number = static_cast<double>(value) / 1e6;
        const NumberText exact = json_number(value, 6);
        EXPECT(std::strtod(exact.text, nullptr) == number);
        EXPECT(parse_micro(exact.view()) == value);

        const int shown = static_cast<int>(random() % 6);
        char expected[40];
        std::snprintf(expected, sizeof expected, "%.*f", shown, number);
        const NumberText text = shown_number(value, shown);
        std::string plain;
        for (char c : text.view()) {
            if (c != ',') plain += c;
        }
        EXPECT(plain == expected || (std::strtod(expected, nullptr) == 0 && "-" + plain == expected));
    }
}

}

int main() {
    test_parse();
    test_divide();
    test_json_numbers();
    test_shown_numbers();
    test_rounding();
    test_against_the_c_library();
}
