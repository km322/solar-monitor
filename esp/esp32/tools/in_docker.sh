#!/usr/bin/env bash
set -euo pipefail

project=/work/esp/esp32
export CCACHE_DIR=/cache/ccache PYTHONDONTWRITEBYTECODE=1

build_firmware() {
    local variant="$1" defaults="$project/sdkconfig.defaults" stamp
    [ "$variant" != qemu ] || defaults="$defaults;$project/sdkconfig.qemu"
    build="/cache/build/$chip-$variant"
    mkdir -p "$build"
    exec 9>"$build.lock"
    flock 9
    stamp="$project $(cat "$project"/sdkconfig.* "$project"/main/Kconfig* | sha256sum)"
    [ "$(cat "$build/defaults.sha256" 2>/dev/null)" = "$stamp" ] || rm -rf "$build"/*
    idf.py -C "$project" -B "$build" "-DIDF_TARGET=$chip" "-DSDKCONFIG=$build/sdkconfig" \
        "-DSDKCONFIG_DEFAULTS=$defaults" build
    echo "$stamp" >"$build/defaults.sha256"
    chown -R "$OWNER" "$project/managed_components"
}

merge() {
    (cd "$build" && python -m esptool "--chip=$chip" merge-bin "--output=$1" @flash_args)
}

write_licenses() {
    cd "$IDF_PATH"
    tail -n +1 /work/LICENSE "$project/components/solar_core/LICENSE-opower.txt" docs/en/COPYRIGHT.rst LICENSE \
        components/{esp_libc/COPYING.{picolibc,NEWLIB},freertos/FreeRTOS-Kernel/LICENSE.md,http_parser/LICENSE.txt} \
        components/{lwip/lwip/COPYING,mbedtls/mbedtls/LICENSE,wpa_supplicant/README} \
        "$project/managed_components/espressif__mdns/LICENSE"
    head -n 45 components/{esp_system/ubsan.c,sdmmc/sdmmc_common.c,xtensa/include/xtensa/hal.h}
}

command="$1"
chip="$2"
case "$command" in
    build)
        for chip in "${@:2}"; do
            build_firmware board
            merge "/dist/solar-monitor-$chip.bin"
            chown "$OWNER" "/dist/solar-monitor-$chip.bin"
            exec 9>&-
        done
        write_licenses >/dist/solar-monitor-licenses.txt
        chown "$OWNER" /dist/solar-monitor-licenses.txt
        ls -l /dist
        ;;
    size)
        build_firmware board
        idf.py -C "$project" -B "$build" "-DSDKCONFIG=$build/sdkconfig" size size-components
        ;;
    qemu)
        port="$3" panels="$4" fresh="$5"
        build_firmware qemu
        flash="/cache/qemu/$chip-$port.bin"
        mkdir -p /cache/qemu
        merge "$build/merged.bin"
        exec 9>&-
        if [ -n "$fresh" ] || [ ! -f "$flash" ]; then
            head -c 4194304 /dev/zero | tr '\0' '\377' >"$flash"
        fi
        dd "if=$build/merged.bin" "of=$flash" conv=notrunc bs=64K status=none
        python3 "$project/tools/practice_pvs.py" --port 18443 --panels "$panels" &
        card=""
        [ ! -f /card.img ] || card=" -drive file=/card.img,if=sd,format=raw"
        exec idf.py -C "$project" -B "$build" "-DSDKCONFIG=$build/sdkconfig" qemu --flash-file "$flash" \
            --qemu-extra-args "-nic user,model=open_eth,hostfwd=tcp::8080-:80$card"
        ;;
    update-test)
        python3 "$project/tools/update_test.py" "/cache/build/$chip-update-test"
        chown -R "$OWNER" "$project/managed_components"
        ;;
esac
