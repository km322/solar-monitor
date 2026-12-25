#pragma once

#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "solar/types.hpp"

/// The lock between the PVS task and the web server's.
class TaskLock final : public solar::Lock {
   public:
    TaskLock() : mutex_(xSemaphoreCreateMutexStatic(&storage_)) {}
    void take() override { xSemaphoreTake(mutex_, portMAX_DELAY); }
    void give() override { xSemaphoreGive(mutex_); }

   private:
    StaticSemaphore_t storage_;
    SemaphoreHandle_t mutex_;
};
