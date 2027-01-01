#include "solar/roof.hpp"

#include <memory>
#include <random>
#include <string>

#include "expect.hpp"

using solar::Roof;

namespace {

/// Reads a copy that ends where its memory ends, so that ASan sees every byte read behind it.
Roof check(std::string_view text) {
    const auto copy = std::make_unique<char[]>(text.size());
    text.copy(copy.get(), text.size());
    return solar::check_roof({copy.get(), text.size()});
}

bool valid(std::string_view text) { return check(text) == Roof::kLayout; }

std::string layout(const std::string& sections) { return R"({"layout": {"sections": [)" + sections + "]}}"; }

std::string cells(int count, int first = 0) {
    std::string text;
    for (int i = first; i < first + count; ++i) {
        text += (i > first ? ", " : "") + (R"({"sn": "E)" + std::to_string(1000 + i)) + R"(", "row": )" +
                std::to_string(i / 8) + R"(, "col": )" + std::to_string(i % 8) + ".5}";
    }
    return text;
}

std::string section(const std::string& its_cells = "") {
    return R"({"name": "Garage", "faces": 180, "tilt": 20, "panels": "portrait", "x": 0.0, "y": 0.0, "cells": [)" +
           its_cells + "]}";
}

std::string repeated(const std::string& text, int count, const char* separator = "") {
    std::string all;
    for (int i = 0; i < count; ++i) all += (i ? separator : "") + text;
    return all;
}

/// One section with one panel, and one value replaced.
std::string with(const std::string& old_text, const std::string& new_text) {
    std::string text = layout(section(R"({"sn": "A1", "row": 7, "col": 8})"));
    const size_t at = text.find(old_text);
    EXPECT(at != text.npos);
    return text.replace(at, old_text.size(), new_text);
}

void test_shapes() {
    EXPECT(check(R"({"layout": null})") == Roof::kNone);
    EXPECT(check(" {\t\"layout\"\r\n:null } ") == Roof::kNone);
    EXPECT(valid(layout("")));
    EXPECT(valid(layout(section(cells(3)))));
    EXPECT(valid(R"({"layout":{"sections":[{"cells":[{"col":0,"sn":"A","row":1}],"y":1,"x":-1,"panels":"landscape",)"
                 R"("tilt":0,"faces":0,"name":"\u2600"}]}})"));
    for (const char* text : {"", "null", "[]", "{}", "{", "x=1", R"({"layout": 1})", R"({"layout": []})",
                             R"({"layout": {}})", R"({"layout": nul})", R"({"layout": null}})", R"({"layout": null,})",
                             R"({"layout": null, "layout": null})", R"({"layout": {"sections": [,]}})",
                             R"({"layout": {"sections": [], "more": 1}})", R"({"layout": {"sections": null}})",
                             "\xEF\xBB\xBF{\"layout\": null}"}) {
        EXPECT(check(text) == Roof::kInvalid);
    }
}

void test_panel_numbers() {
    const auto numbered = [](const std::string& numbers) {
        return R"({"layout": {"sections": [)" + section(cells(2)) + R"(], "numbers": )" + numbers + "}}";
    };
    for (const int count : {0, 1, 64, 65}) {
        std::string list;
        for (int i = 0; i < count; ++i) list += (i ? ", \"E" : "\"E") + std::to_string(i) + "\"";
        EXPECT(valid(numbered("[" + list + "]")) == (count <= 64));
    }
    for (const char* numbers : {"null", "{}", "\"A\"", "[1]", "[\"\"]", "[\"a b\"]", R"(["A", "\u0041"])"}) {
        EXPECT(!valid(numbered(numbers)));
    }
    EXPECT(!valid(R"({"layout": {"numbers": []}})"));

    const std::string roof = numbered(R"(["B", "\u0041"])");
    const solar::RoofSerials serials = solar::roof_numbers(roof);
    EXPECT(serials.count == 2 && serials.find("B") == 0 && serials.find("A") == 1 && serials.find("E1000") == -1);
    EXPECT(solar::roof_numbers(roof.substr(1)).count == 0 && solar::roof_numbers("").count == 0);
}

void test_members() {
    for (const char* member : {R"("name": "Garage", )", R"("tilt": 20, )", R"("x": 0.0, )", R"("sn": "A1", )"}) {
        EXPECT(!valid(with(member, "")));
        EXPECT(!valid(with(member, std::string(member) + member)));
        EXPECT(!valid(with(member, std::string(member) + R"("color": "red", )")));
    }
    EXPECT(valid(with("\"sn\"", R"("\u0073n")")));
}

void test_limits() {
    EXPECT(valid(layout(repeated(section(), 12, ", "))));
    EXPECT(!valid(layout(repeated(section(), 13, ", "))));
    EXPECT(valid(layout(section(cells(32)) + "," + section(cells(32, 32)))));
    EXPECT(!valid(layout(section(cells(32)) + "," + section(cells(33, 32)))));
    EXPECT(!valid(layout(section(cells(2)) + "," + section(cells(1, 1)))));
    EXPECT(!valid(layout(section(R"({"sn": "A1", "row": 0, "col": 0}, {"sn": "\u00411", "row": 0, "col": 1})"))));
}

void test_text() {
    for (const std::string& name : {std::string("x"), std::string(40, 'x'), repeated("\xE2\x98\x80", 40),
                                    repeated("\xF0\x9F\x8F\xA0", 40), repeated(R"(\uD83C\udfe0)", 40),
                                    repeated(R"(\ud83c)", 40), std::string(R"(\"\\\/\b\f\n\r\t)")}) {
        EXPECT(valid(with("Garage", name)));
        EXPECT(!valid(with("Garage", name + std::string(40, 'x'))));
    }
    for (const char* name : {"", "a\tb", "\\", R"(\x41)", R"(\u12)", R"(\u12g4)", "\xE9", "\xED\xA0\x80", "\xC0\x80",
                             "\xF4\x90\x80\x80", "\xE2\x98"}) {
        EXPECT(!valid(with("Garage", name)));
    }
    EXPECT(valid(with("A1", repeated("a-Z0", 8))));
    for (const std::string& serial : {std::string(), std::string(33, 'x'), std::string("a b"), std::string("a_b"),
                                      std::string("\xC3\xA9"), std::string(R"(A\n)"), std::string(R"(\u0141)")}) {
        EXPECT(!valid(with("A1", serial)));
    }
    EXPECT(!valid(with("portrait", "Portrait")));
    EXPECT(!valid(with("\"A1\"", "1234")));
}

void test_numbers() {
    for (const char* faces : {"0", "359", "359.0", "22.5", "-0", "3.59e2", "35900E-2", "0.00359e+5"}) {
        EXPECT(valid(with("180", faces)));
    }
    for (const char* faces : {"-1", "-0.1", "359.5", "360", "359.00000000000000000000001", "1e3", "1e999999999", "0e1000000000", "01",
                              "+1", ".5", "1.", "1e", "1e+", "0x1", "\"180\"", "null", "true", "NaN", "-", ""}) {
        EXPECT(!valid(with("180", faces)));
    }
    EXPECT(valid(with("20", "60")) && !valid(with("20", "60.1")));
    for (const char* x : {"100", "-100", "-100.000", "1e-7", "-1e2", "1e-999999999", "0e999999999"}) EXPECT(valid(with("0.0", x)));
    for (const char* x : {"100.1", "-100.0001", "-1e3", "1e-1000000000", "0e0000000001"}) EXPECT(!valid(with("0.0", x)));
    for (const char* row : {"63", "0.5", "62.50", "5e-1", "125e-1"}) EXPECT(valid(with("7", row)));
    for (const char* row : {"63.5", "64", "-0.5", "0.25", "0.55", "0.50000000000000000001", "5e-2"}) {
        EXPECT(!valid(with("7", row)));
    }
}

void test_cut_and_changed_text() {
    const std::string whole = layout(section(cells(6)) + ", " + section(R"({"sn": "\u0041", "row": 6e1, "col": 0.5})"));
    for (size_t length = 0; length < whole.size(); ++length) {
        EXPECT(check(std::string_view(whole).substr(0, length)) == Roof::kInvalid);
    }
    constexpr std::string_view kLikely = "{}[]\",:\\u0159.-eE \xF0\x9F\xED";
    std::minstd_rand random(5);
    int still_valid = 0;
    for (int run = 0; run < 200'000; ++run) {
        std::string text = whole;
        for (int changes = 1 + static_cast<int>(random() % 4); changes > 0; --changes) {
            const size_t at = random() % text.size();
            const char c = random() % 2 ? kLikely[random() % kLikely.size()] : static_cast<char>(random());
            switch (random() % 3) {
                case 0: text[at] = c; break;
                case 1: text.insert(at, 1, c); break;
                default: text.erase(at, 1 + random() % 8);
            }
        }
        still_valid += valid(text);
    }
    EXPECT(still_valid > 1000 && still_valid < 100'000);
}

}

int main() {
    test_shapes();
    test_panel_numbers();
    test_members();
    test_limits();
    test_text();
    test_numbers();
    test_cut_and_changed_text();
}
