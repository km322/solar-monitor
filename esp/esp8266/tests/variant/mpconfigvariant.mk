FROZEN_MANIFEST = ../../lib/micropython-lib/python-stdlib/ssl/manifest.py

MICROPY_PY_BTREE = 0
MICROPY_PY_FFI = 0
MICROPY_SSL_AXTLS = 1

AXTLS_DEFS_EXTRA = -DRT_MAX_PLAIN_LENGTH=1024 -DRT_EXTRA=4096 -include $(VARIANT_DIR)/heap.h
