#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'END'
Build the ESP32 firmware, or try it in an emulator, with nothing installed but Docker.

  ./build.sh [build] [chip|all]     make dist/solar-monitor-<chip>.bin, the one file to flash,
                                    and the licenses of what is in it
  ./build.sh qemu [chip] [options]  run the firmware in QEMU against a practice PVS; the dashboard
                                    opens at http://127.0.0.1:18080 (Ctrl+C stops it)
      on its setup page: any Wi-Fi name, serial ZT000000000000T0001, PVS address 10.0.2.2:18443
      --port N      another port on this computer
      --panels N    a practice PVS with N panels (default 48)
      --card FILE   an SD card: the image of a FAT32 disk, whose size is a power of 2 (esp32 only).
                    Type any pins on the setup page
      --fresh       start with an empty flash; otherwise settings and history are kept, as they
                    are when a board is updated over USB
      --detach      run in the background: "docker logs -f solar-monitor-qemu-<port>" shows the
                    board's log, "docker stop solar-monitor-qemu-<port>" stops it
  ./build.sh update-test            try the Update button in QEMU with a pretend GitHub (esp32 only)
  ./build.sh size [chip]            what takes up flash and RAM
  ./build.sh clean                  throw away the build cache

Chips: esp32 (default), esp32s3, esp32c3, esp32c6. QEMU has no esp32c6.
END
}
fail() { echo "build.sh: $*" >&2; exit 2; }

image="espressif/idf:v6.1.1@sha256:2b4f966c37eaedc19542b0637a5f850b2eff9478d8e858192aa0073d92c2dc91"
volume="solar-monitor-esp32"
here="$(cd "$(dirname "$0")" && pwd)"
repo="$(dirname "$(dirname "$here")")"

command="build"
case "${1:-}" in
    build|qemu|update-test|size|clean) command="$1"; shift ;;
    -h|--help|help) usage; exit 0 ;;
esac
chips=(esp32)
case "${1:-}" in
    esp32|esp32s3|esp32c3|esp32c6) chips=("$1"); shift ;;
    all) chips=(esp32 esp32s3 esp32c3 esp32c6); shift ;;
    ""|--*) ;;
    *) fail "unknown chip or command '$1' (see ./build.sh --help)" ;;
esac
[ "$command" = build ] || [ "${#chips[@]}" = 1 ] || fail "'$command' takes one chip"
[ "$command ${chips[0]}" != "qemu esp32c6" ] || fail "QEMU has no esp32c6; try esp32, esp32s3 or esp32c3"
[ "$command" != update-test ] || [ "${chips[0]}" = esp32 ] || fail "'update-test' is only for the esp32"

port=18080
panels=48
fresh=""
card=()
terminal=()
if [ -t 0 ] && [ -t 1 ]; then terminal=(-it); fi
while [ $# -gt 0 ]; do
    [ "$command" = qemu ] || fail "'$command' has no option '$1' (see ./build.sh --help)"
    case "$1" in
        --port) port="${2:?--port needs a number}"; shift 2 ;;
        --panels) panels="${2:?--panels needs a number}"; shift 2 ;;
        --card)
            folder="$(cd "$(dirname "${2:?--card needs a file}")" && pwd)"
            card=(--mount "type=bind,source=$folder/$(basename "$2"),target=/card.img"); shift 2 ;;
        --fresh) fresh="fresh"; shift ;;
        --detach) terminal=(-d); shift ;;
        *) fail "unknown option '$1' (see ./build.sh --help)" ;;
    esac
done
command -v docker >/dev/null || fail "Docker is needed: https://docs.docker.com/get-docker/"

mkdir -p "$here/dist" "$here/managed_components"
in_docker() {
    docker run --rm --init \
        -v "$repo:/work:ro" -v "$volume:/cache" -v "$here/dist:/dist" \
        -v "$here/managed_components:/work/esp/esp32/managed_components" \
        -e "OWNER=$(id -u):$(id -g)" "$@"
}

case "$command" in
    build|size|update-test)
        in_docker "$image" /work/esp/esp32/tools/in_docker.sh "$command" "${chips[@]}"
        ;;
    qemu)
        echo "Dashboard: http://127.0.0.1:$port (once the board says it is ready)"
        in_docker ${terminal[@]+"${terminal[@]}"} ${card[@]+"${card[@]}"} --name "solar-monitor-qemu-$port" -p "127.0.0.1:$port:8080" \
            "$image" /work/esp/esp32/tools/in_docker.sh qemu "${chips[0]}" "$port" "$panels" "$fresh"
        ;;
    clean)
        docker volume rm "$volume"
        ;;
esac
