#include <random>
#include <string>

#include "expect.hpp"
#include "solar/json_reader.hpp"

using namespace solar;

namespace {

/// Writes down all that it hears, and stops at `stop_at`.
class Notes final : public JsonSink {
   public:
    bool on_value(std::string_view path, const JsonValue& value) override {
        static constexpr const char* kKinds[] = {"text", "plain", "null", "too long"};
        text += std::string(path) + " = " + kKinds[static_cast<int>(value.kind)] + " " + std::string(value.text) + "\n";
        return path != stop_at;
    }
    bool on_end(std::string_view path) override {
        text += std::string(path) + " ends\n";
        return path != stop_at;
    }
    std::string text;
    std::string stop_at = "nothing";
};

struct Read {
    std::string notes;
    bool done, stopped;
};

Read read(std::string_view json, size_t cut, const std::string& stop_at = "nothing") {
    Notes notes;
    notes.stop_at = stop_at;
    char value[8];
    JsonReader reader(notes, value, sizeof value);
    if (reader.feed(json.substr(0, cut))) reader.feed(json.substr(cut));
    return {notes.text, reader.done(), reader.stopped()};
}

void expect_notes(std::string_view json, std::string_view notes) {
    for (size_t cut = 0; cut <= json.size(); ++cut) {
        const Read got = read(json, cut);
        EXPECT(got.done && !got.stopped);
        EXPECT(got.notes == notes);
    }
}

void test_paths() {
    expect_notes(R"({"a": 1, "b": {"c": [true, {"d": "x"}, [null]]}, "e": []})",
                 "a = plain 1\n"
                 "b.c[] = plain true\n"
                 "b.c[].d = text x\n"
                 "b.c[] ends\n"
                 "b.c[][] = null null\n"
                 "b.c[] ends\n"
                 "b.c ends\n"
                 "b ends\n"
                 "e ends\n"
                 " ends\n");
}

void test_halves_of_a_pair() {
    expect_notes(R"({"a": "\ud83d", "b": "\ude00", "c": "\ud83d\n", "d": "\ud83d\u0041", "e": "\ud83d\ud83d\ude00"})",
                 "a = text \xEF\xBF\xBD\nb = text \xEF\xBF\xBD\nc = text \xEF\xBF\xBD\n\n"
                 "d = text \xEF\xBF\xBD" "A\ne = text \xEF\xBF\xBD\xF0\x9F\x98\x80\n ends\n");
}

void test_values_that_are_too_long() {
    expect_notes(R"({"a": "12345678", "b": "123456789", "c": "\u00e9\n"})",
                 "a = text 12345678\n"
                 "b = too long \n"
                 "c = text \xC3\xA9\n\n"
                 " ends\n");
}

void test_paths_that_are_too_long() {
    const std::string longest(JsonReader::kPathBytes, 'x');
    expect_notes("{\"" + longest + "\": 1, \"" + longest + "y\": 1, \"z\": 2}", longest + " = plain 1\nz = plain 2\n ends\n");
}

void test_stops_when_asked() {
    constexpr std::string_view kJson = R"({"a": {"b": 1}, "c": 2})";
    EXPECT(read(kJson, 0, "a").notes == "a.b = plain 1\na ends\n");
    EXPECT(read(kJson, 0, "a").stopped && !read(kJson, 0, "a").done);
    EXPECT(read(kJson, 0, "a.b").notes == "a.b = plain 1\n");
}

void test_depth() {
    const auto nested = [](int lists) {
        return "{\"a\": " + std::string(lists, '[') + std::string(lists, ']') + "}";
    };
    EXPECT(read(nested(JsonReader::kMaxDepth - 1), 0).done);
    EXPECT(!read(nested(JsonReader::kMaxDepth), 0).done);
}

void test_survives_any_bytes() {
    std::mt19937 random(3);
    constexpr std::string_view kLikely = "{}[]\",:\\u0dDcC8/ntfalsr ";
    for (int round = 0; round < 100'000; ++round) {
        std::string text = "{\"a\"";
        for (int i = 0; i < 20; ++i) {
            text += random() % 8 ? kLikely[random() % kLikely.size()] : static_cast<char>(random());
        }
        read(text, random() % text.size());
    }
}

}

/// Values, escapes and what is not JSON: see test_vars.cpp, whose parser is made of this one.
int main() {
    test_paths();
    test_halves_of_a_pair();
    test_values_that_are_too_long();
    test_paths_that_are_too_long();
    test_stops_when_asked();
    test_depth();
    test_survives_any_bytes();
}
