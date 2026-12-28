#pragma once

#include <string>

#include "solar/http.hpp"

/// Keeps the parts of an answer. It has two files: "index.html" and "app.js".
class FakeResponse : public solar::Response {
   public:
    int status = 0;
    std::string type, cache_control, headers, body;

    void start(int new_status, const char* new_type, const char* new_cache_control,
               std::string_view new_headers) override {
        status = new_status;
        type = new_type;
        cache_control = new_cache_control;
        headers = new_headers;
    }
    bool write(std::string_view piece) override {
        body += piece;
        return true;
    }
    bool send_file(std::string_view name) override {
        if (name != "app.js" && name.substr(0, 10) != "index.html") return false;
        start(200, "", "no-cache", "");
        body = name;
        return true;
    }
    void allow_more_time() override {}
};
