#include <string>

#include "expect.hpp"
#include "text_sink.hpp"

using namespace solar;

namespace {

std::string quoted(std::string_view text) {
    return json_text([&](Json& json) { json.string(text); });
}

void test_commas_and_nesting() {
    const std::string text = json_text([](Json& json) {
        json.begin_object();
        json.key("a").integer(1);
        json.key("b").begin_array().end_array();
        json.key("c").begin_array().boolean(true).null().begin_object().end_object().string("x").end_array();
        json.key("d").begin_object().key("e").boolean(false).end_object();
        json.end_object();
    });
    EXPECT(text == R"({"a": 1, "b": [], "c": [true, null, {}, "x"], "d": {"e": false}})");
}

void test_compact() {
    TextSink sink;
    Out out(sink);
    Json json(out, Json::Style::kCompact);
    json.begin_object().key("a").begin_array().integer(1).null().end_array().key("b").string("x, y: z").end_object();
    out.finish();
    EXPECT(sink.text == R"({"a":[1,null],"b":"x, y: z"})");
}

void test_numbers() {
    const std::string text = json_text([](Json& json) {
        json.begin_array();
        json.integer(INT64_MIN).integer(0).integer(std::nullopt).integer(std::optional<int64_t>(7));
        json.micro(1'500'000).micro(std::nullopt).watts(381'520).watts(std::nullopt).number(565, 1);
        json.end_array();
    });
    EXPECT(text == "[-9223372036854775808, 0, null, 7, 1.5, null, 381.52, null, 56.5]");
}

void test_strings_as_python_writes_them() {
    EXPECT(quoted("a\"b\\c/\b\f\n\r\t\x01\x7f") == R"("a\"b\\c/\b\f\n\r\t\u0001\u007f")");
    EXPECT(quoted("caf\xC3\xA9 \xE2\x82\xAC \xF0\x9F\x8C\x9E") == R"("caf\u00e9 \u20ac \ud83c\udf1e")");
}

void test_broken_utf8_is_replaced() {
    EXPECT(quoted("a\xFFz") == R"("a\ufffdz")");
    EXPECT(quoted("a\xC3") == R"("a\ufffd")");
    EXPECT(quoted("\xE2\x82z") == R"("\ufffdz")");
    EXPECT(quoted("\xC0\x80") == R"("\ufffd")");
    EXPECT(quoted("\xED\xA0\x80") == R"("\ufffd")");
}

void test_html() {
    TextSink sink;
    Out out(sink);
    out.put_html("<a href=\"x\">Tom & 'Jo'</a>");
    EXPECT(out.finish());
    EXPECT(sink.text == "&lt;a href=&quot;x&quot;&gt;Tom &amp; &#x27;Jo&#x27;&lt;/a&gt;");
}

void test_pieces() {
    TextSink sink;
    Out out(sink);
    const std::string long_text(2 * Out::kPieceBytes + 5, 'x');
    out.put(long_text);
    EXPECT(sink.text.size() == 2 * Out::kPieceBytes);
    EXPECT(out.finish());
    EXPECT(sink.text == long_text);
}

void test_the_rest_is_skipped_once_the_reader_is_gone() {
    TextSink sink;
    sink.pieces_left = 1;
    Out out(sink);
    out.put(std::string(3 * Out::kPieceBytes, 'x'));
    EXPECT(out.failed());
    sink.pieces_left = 5;
    out.put("more");
    EXPECT(!out.finish());
    EXPECT(sink.text.size() == Out::kPieceBytes);
}

}

int main() {
    test_commas_and_nesting();
    test_compact();
    test_numbers();
    test_strings_as_python_writes_them();
    test_broken_utf8_is_replaced();
    test_html();
    test_pieces();
    test_the_rest_is_skipped_once_the_reader_is_gone();
}
