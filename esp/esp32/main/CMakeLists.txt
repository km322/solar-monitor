idf_component_register(
    SRCS app_main.cpp card_task.cpp clock.cpp display.cpp history_flash.cpp https.cpp net_common.cpp net_qemu.cpp
         net_wifi.cpp panel_qemu.cpp panel_spi.cpp pge.cpp pins.cpp probe.cpp pvs_link.cpp pvs_task.cpp scanner.cpp
         sd_card.cpp settings.cpp setup_mode.cpp slots.cpp timer.cpp watch.cpp web.cpp
    INCLUDE_DIRS "."
    REQUIRES solar_core esp_wifi esp_eth esp_netif esp_event nvs_flash esp_partition esp_http_server http_parser
             mbedtls app_update esp_app_format bootloader_support spi_flash esp_timer esp_driver_gpio esp_driver_ledc
             esp_driver_sdmmc esp_driver_sdspi esp_driver_spi espcoredump fatfs lwip mdns)

target_compile_options(${COMPONENT_LIB} PRIVATE -std=gnu++17 -Wall -Wextra)
string(TIMESTAMP built_at "%s" UTC)
set_source_files_properties(clock.cpp PROPERTIES COMPILE_DEFINITIONS "SM_BUILT_AT=${built_at}")

set(static_dir "${CMAKE_CURRENT_LIST_DIR}/../../../solar_monitor/static")
set(embed_tool "${CMAKE_CURRENT_LIST_DIR}/../tools/embed_dashboard.py")
set(generated "${CMAKE_CURRENT_BINARY_DIR}/dashboard")
file(GLOB_RECURSE static_files CONFIGURE_DEPENDS "${static_dir}/*")
idf_build_get_property(python PYTHON)
add_custom_command(
    OUTPUT "${generated}/dashboard_files.bin" "${generated}/dashboard_files.inc"
    COMMAND ${python} "${embed_tool}" "${generated}"
    DEPENDS ${static_files} "${embed_tool}" "${static_dir}/../__init__.py" "${static_dir}/../web.py"
    VERBATIM)
add_custom_target(dashboard_files DEPENDS "${generated}/dashboard_files.bin" "${generated}/dashboard_files.inc")
add_dependencies(${COMPONENT_LIB} dashboard_files)
target_include_directories(${COMPONENT_LIB} PRIVATE "${generated}")
target_add_binary_data(${COMPONENT_LIB} "${generated}/dashboard_files.bin" BINARY DEPENDS dashboard_files)
