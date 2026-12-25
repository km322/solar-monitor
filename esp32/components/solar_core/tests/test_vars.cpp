#include <random>

#include "expect.hpp"
#include "fixtures.hpp"
#include "solar/vars.hpp"

using namespace solar;

namespace {

struct Parsed {
    bool good;
    int found;
    Vars vars;
};

Parsed parse(std::string_view text, size_t cut = 0) {
    VarsMap sink;
    VarsParser parser(sink);
    const bool fed = parser.feed(text.substr(0, cut)) && parser.feed(text.substr(cut));
    return {fed && parser.finish(), parser.found(), sink.vars};
}

void expect_vars(std::string_view text, const Vars& expected) {
    for (size_t cut = 0; cut <= text.size(); ++cut) {
        const Parsed parsed = parse(text, cut);
        EXPECT(parsed.good);
        EXPECT(parsed.vars == expected);
        EXPECT(parsed.found == static_cast<int>(expected.size()));
    }
}

void test_shapes() {
    expect_vars(R"({"/sys/a": "1", "status": 400, "/sys/b" : "nan"})", {{"/sys/a", "1"}, {"/sys/b", "nan"}});
    expect_vars(R"({"values": [{"name": "/sys/a", "value": "1"}, {"value": 2, "name": "b"}], "count": 2})",
                {{"/sys/a", "1"}, {"b", "2"}});
    expect_vars(R"( {"count": 0, "values": [ ] } )", {});
    expect_vars(R"({"values": [{"name": "/a"}, {"value": "x"}, {}, 7, ["name", "/c"], null]})", {{"/a", ""}});
    expect_vars(R"({"values": "none", "/a": "1"})", {{"/a", "1"}});
    expect_vars("{}", {});
}

void test_values_that_are_not_text() {
    expect_vars(
        R"({"/a": 1.5e3, "/b": null, "/c": true, "/d": {"x": ["}", 1]}, "/e": [], "/f": "null"})",
        {{"/a", "1.5e3"}, {"/b", ""}, {"/c", "true"}, {"/d", R"({"x": ["}", 1]})"}, {"/e", "[]"}, {"/f", "null"}});
}

void test_escapes() {
    expect_vars(R"({"\/a": "\"\\\/\n\u0041\u00e9\u20AC\ud83d\ude00"})",
                {{"/a", "\"\\/\nA\xC3\xA9\xE2\x82\xAC\xF0\x9F\x98\x80"}});
    expect_vars(R"({"/a": "\ude00!"})", {{"/a", "\xEF\xBF\xBD!"}});
}

void test_long_text_is_skipped_whole() {
    const std::string fits(VarsParser::kFieldBytes, 'x');
    const std::string name = "/" + fits;
    expect_vars("{\"/a\": \"" + fits + "\", \"/b\": \"" + fits + "x\", \"" + name + "\": \"1\", \"/c\": \"2\"}",
                {{"/a", fits}, {"/c", "2"}});
    expect_vars(R"({"values": [{"name": "/a", "value": ")" + fits + R"(x"}, {"name": "/b", "value": "1"}]})",
                {{"/b", "1"}});
}

void test_refuses_what_is_not_a_reply() {
    for (const char* text : {"",
                             "[]",
                             "\"/a\"",
                             "7",
                             "{",
                             "{\"/a\"",
                             "{\"/a\": \"1\"",
                             "{\"/a\": \"1\",}",
                             "{\"/a\" \"1\"}",
                             "{\"/a\": }",
                             "{/a: 1}",
                             "{\"/a\": \"1\"]",
                             "{\"/a\": \"1\"} x",
                             "{\"/a\": nul}",
                             "{\"/a\": nan}",
                             "{\"/a\": \"\\x\"}",
                             "{\"/a\": \"\\u12G4\"}",
                             "{\"/a\": \"\n\"}",
                             "{\"/a\": [1,]}",
                             "{,}",
                             "<html>",
                             "{\"/a\": \"1\"}{}"}) {
        EXPECT(!parse(text).good);
    }
    EXPECT(!parse("{\"/a\": " + std::string(40, '[') + std::string(40, ']') + "}").good);
}

void test_survives_any_bytes() {
    std::mt19937 random(2);
    const std::string good = fixture("livedata_pv_only.json");
    constexpr std::string_view kLikely = "{}[]\",:\\u0dDcC8/ntf";
    for (int round = 0; round < 50'000; ++round) {
        std::string text = good;
        for (int change = 0; change < 3; ++change) {
            const char c = random() % 2 ? kLikely[random() % kLikely.size()] : static_cast<char>(random());
            text[random() % text.size()] = c;
        }
        parse(text, random() % text.size());
    }
}

}

int main() {
    test_shapes();
    test_values_that_are_not_text();
    test_escapes();
    test_long_text_is_skipped_whole();
    test_refuses_what_is_not_a_reply();
    test_survives_any_bytes();
}
