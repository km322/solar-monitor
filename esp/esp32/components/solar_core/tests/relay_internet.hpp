#pragma once

#include <iostream>
#include <string>

#include "solar/internet.hpp"

/// Has the Python program at the other end of the pipe make each request: tools/relay.py says how.
class RelayInternet final : public solar::Internet {
   public:
    solar::WebReply ask(const solar::WebRequest& request, solar::WebSink& sink) override {
        std::cout << "fetch\t" << request.total_ms << '\t' << request.url << '\t' << request.headers.size() << '\t';
        request.body ? std::cout << request.body->size() : std::cout << '-';
        std::cout << '\n' << request.headers << request.body.value_or("") << std::flush;

        std::string outcome;
        solar::WebReply reply;
        size_t head_size = 0, body_size = 0;
        std::cin >> outcome >> reply.status >> head_size >> body_size;
        std::cin.get();
        std::string head(head_size, '\0'), body(body_size, '\0');
        std::cin.read(head.data(), static_cast<std::streamsize>(head_size));
        std::cin.read(body.data(), static_cast<std::streamsize>(body_size));
        reply.outcome = outcome == "ok"            ? solar::Outcome::kOk
                        : outcome == "unreachable" ? solar::Outcome::kUnreachable
                        : outcome == "tls"         ? solar::Outcome::kTlsFailed
                        : outcome == "slow"        ? solar::Outcome::kTooSlow
                                                   : solar::Outcome::kBadReply;
        for (size_t at = 0, end; (end = head.find("\r\n", at)) != head.npos; at = end + 2) {
            const std::string_view line(head.data() + at, end - at);
            const size_t colon = line.find(": ");
            sink.on_header(line.substr(0, colon), line.substr(colon + 2));
        }
        for (size_t at = 0; at < body.size(); at += kPieceBytes) {
            if (!sink.on_body(std::string_view(body).substr(at, kPieceBytes))) return {solar::Outcome::kStopped, reply.status};
        }
        return reply;
    }

   private:
    static constexpr size_t kPieceBytes = 1000;
};
