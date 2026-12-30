/** TLS takes its memory from MicroPython's heap, as in ports/esp8266/posix_helpers.c. */

#include <stdlib.h>
#include "py/gc.h"

#define malloc(size) gc_alloc(size, 0)
#define calloc(count, size) gc_alloc((count) * (size), 0)
#define realloc(pointer, size) gc_realloc(pointer, size, true)
#define free(pointer) gc_free(pointer)
