/* Host build of bupraw.c for test_bupraw.py: reads a 32 KB logical image from stdin, prints the save as hex. */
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
    int n = bupraw_find(rd, argv[1], out, argc > 2 ? atoi(argv[2]) : (int)sizeof(out));
    printf("%d ", n);
    for (int i = 0; i < n; i++) printf("%02x", out[i]);
    printf("\n");
    return 0;
}
