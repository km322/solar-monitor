#pragma once

#include <string>

#include "solar/json.hpp"

/// Keeps an answer as one text. After `pieces_left` pieces the reader is gone.
class TextSink final : public solar::Sink {
   public:
    bool write(std::string_view piece) override {
        if (pieces_left == 0) return false;
        --pieces_left;
        text += piece;
        return true;
    }
    std::string text;
    int pieces_left = -1;
};

/// What `write(json)` writes.
template <typename Write>
std::string json_text(Write write) {
    TextSink sink;
    solar::Out out(sink);
    solar::Json json(out);
    write(json);
    out.finish();
    return sink.text;
}
