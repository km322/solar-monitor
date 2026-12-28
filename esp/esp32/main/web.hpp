#pragma once

#include <cstdint>

#include "esp_http_server.h"
#include "solar/json.hpp"
#include "solar/setup.hpp"
#include "solar/web.hpp"

namespace web {

/// The dashboard's version number.
const char* version();

/// Holds the body of the request that is being answered. A GET has none, so the roof drawing is read into it.
extern char body_buffer[solar::kMaxBodyBytes];

/// Serves the dashboard. `check` hands a request for the connection test to the task that runs it, which must
/// answer it with answer_check(); it returns false if a test is running already.
void start_dashboard(solar::Dashboard& dashboard, bool (*check)(httpd_req_t* request));

/// Answers a request that was handed over with the JSON that `write` writes. From any task.
void answer_check(httpd_req_t* request, void (*write)(solar::Json& json));

/// Serves the setup page. `done` is called once settings are saved; the phone may still be reading the reply.
void start_setup(solar::SetupSite& site, void (*done)());

/// Since the last request, or the start.
uint32_t idle_seconds();

}
