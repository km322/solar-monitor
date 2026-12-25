#pragma once

#include "esp_http_server.h"
#include "solar/check.hpp"

/// The one task that talks to the PVS.
namespace pvs_task {

/// `worker` and `tools` must stay.
void start(solar::PvsWorker& worker, const solar::CheckTools& tools);

/// Has the connection test answer this request between two polls; false if a test is waiting or running already.
bool check(httpd_req_t* request);

}
