/* Host build of bupraw.c for test_bupraw.py: reads a 32 KB logical image from stdin, prints the save as hex.
 * Args: NAME [MAX [DEFAULT_HEX]]: with DEFAULT_HEX, what bupraw_share offers a session instead. */
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include "bupraw.h"

static uint8_t img[32768];
static uint8_t rd(uint32_t i) { return img[i % sizeof(img)]; }

int main(int argc, char** argv)
{
    static uint8_t out[8192];
    if (fread(img, 1, sizeof(img), stdin) != sizeof(img)) return 2;
    static uint8_t def[8192];
    int max = argc > 2 ? atoi(argv[2]) : (int)sizeof(out), deflen = 0;
    int n = bupraw_find(rd, argv[1], out, max);
    if (argc > 3) {
        for (const char* h = argv[3]; h[0] && h[1] && deflen < (int)sizeof(def); h += 2) {
            unsigned v;
            if (sscanf(h, "%2x", &v) != 1) return 2;
            def[deflen++] = (uint8_t)v;
        }
        n = bupraw_share(out, n, max, deflen ? def : 0, deflen);
    }
    printf("%d ", n);
    for (int i = 0; i < n; i++) printf("%02x", out[i]);
    printf("\n");
    return 0;
}
