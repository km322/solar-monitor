#include "solar/vars.hpp"

#include "text.hpp"

namespace solar {
namespace {

constexpr int kReplyDepth = 1;

}

bool VarsParser::on_value(std::string_view path, const JsonValue& value) {
    const bool too_long = value.kind == JsonValue::Kind::kTooLong;
    const std::string_view text = value.kind == JsonValue::Kind::kNull ? std::string_view() : value.text;
    const bool is_name = path == "values[].name";
    if (is_name || path == "values[].value") {
        (is_name ? name_ : item_).assign(text);
        too_long_ |= too_long;
    } else if (reader_.depth() == kReplyDepth && starts_with(path, "/") && path.size() <= kFieldBytes && !too_long) {
        emit(path, text);
    }
    return true;
}

bool VarsParser::on_end(std::string_view path) {
    if (path != "values[]") return true;
    if (!name_.empty() && !too_long_) emit(name_.view(), item_.view());
    name_ = item_ = Field{};
    too_long_ = false;
    return true;
}

void VarsParser::emit(std::string_view name, std::string_view value) {
    ++found_;
    sink_.on_var(name, value);
}

}
