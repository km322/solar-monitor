FROM debian:13-slim
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates gcc gcc-arm-linux-gnueabihf git libc6-dev libc6-dev-armhf-cross make python3 qemu-user \
    && rm -rf /var/lib/apt/lists/*
RUN git clone -q --depth 1 -b v1.29.0 https://github.com/micropython/micropython.git /micropython \
    && git -C /micropython submodule update -q --init --depth 1 lib/axtls lib/micropython-lib
COPY variant /variant
RUN make -C /micropython/mpy-cross \
    && make -C /micropython/ports/unix VARIANT_DIR=/variant CROSS_COMPILE=arm-linux-gnueabihf- LDFLAGS_EXTRA=-static
WORKDIR /repo
CMD ["python3", "-m", "unittest", "-v", "esp/esp8266/tests/test_board.py"]
