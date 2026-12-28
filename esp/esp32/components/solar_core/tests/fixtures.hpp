#pragma once

#include <fstream>
#include <iterator>
#include <map>
#include <string>

#include "expect.hpp"
#include "solar/vars.hpp"

/// A captured PVS reply of the Python app's practice PVS.
inline std::string fixture(const std::string& name) {
    std::ifstream file("../../../../solar_monitor/dev/fixtures/" + name);
    EXPECT(file.good());
    return {std::istreambuf_iterator<char>(file), {}};
}

using Vars = std::map<std::string, std::string>;

class VarsMap final : public solar::VarSink {
   public:
    void on_var(std::string_view name, std::string_view value) override {
        vars[std::string(name)] = std::string(value);
    }
    Vars vars;
};

/// The reply with these variables, as an object or as a list.
inline std::string vars_reply(const Vars& vars, bool as_list = false) {
    std::string text = as_list ? R"({"values": [)" : "{";
    const char* separator = "";
    for (const auto& [name, value] : vars) {
        text += separator;
        text += as_list ? R"({"name": ")" + name + R"(", "value": ")" + value + "\"}"
                        : "\"" + name + "\": \"" + value + "\"";
        separator = ", ";
    }
    return text + (as_list ? R"(], "count": )" + std::to_string(vars.size()) + "}" : "}");
}
