#pragma once

#include <initializer_list>

#include "solar/internet.hpp"
#include "solar/types.hpp"

/// HTTPS requests. They feed the calling task's watchdog at every network step, because several slow replies in a row
/// can take longer than that allows.
namespace https {

enum class Certificate : uint8_t { kChecked, kIgnored };

struct Limits {
    uint32_t step_ms;
    uint32_t total_ms;
};

/// Sends the parts of a request to `host`, a name or address with or without a port, and reads the reply. Each header's
/// value is put together in `value`.
solar::WebReply exchange(const solar::Host& host, Certificate certificate, const Limits& limits,
                         std::initializer_list<std::string_view> request, char* value, size_t room,
                         solar::WebSink& sink);

class Internet final : public solar::Internet {
   public:
    solar::WebReply ask(const solar::WebRequest& request, solar::WebSink& sink) override;
};

}
