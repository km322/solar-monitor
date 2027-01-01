#pragma once

#include "esp_http_server.h"
#include "solar/check.hpp"
#include "solar/web.hpp"

/// The one task that talks to the PVS and to the internet, so there is never more than one secure connection.
namespace pvs_task {

/// What it gets must outlive the task. `pge` is null without the check against PG&E.
void start(solar::PvsWorker& worker, const solar::CheckTools& tools, solar::Updater& updater, solar::PgeSync* pge);

/// Answers this request between two polls, as `what` says; false if another one is waiting or running already.
bool check(httpd_req_t* request, solar::Dashboard::Next what);

}
