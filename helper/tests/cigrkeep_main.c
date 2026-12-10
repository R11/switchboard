/* cigrkeep_main.c - igrkeep.c on the host for test_igrkeep. argv: the word at 0x0600026C, then "sealed", "broken" or
 * "zero" for the stub home. Prints "kept K", "copy C" (1: the copy equals the home), "sum S" (the copy's sum) and
 * "vector V W" (igr_read_vector of 0x00200000 and of 0x06004000). */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "igrkeep.h"

static uint32_t execdmp, home[IGR_STUB_LONGS];

uint32_t host_r32(uint32_t a)
{
    if (a == IGR_EXECDMP_CELL) return execdmp;
    if (a >= IGR_STUB_ADDR && a < IGR_STUB_ADDR + 4u * IGR_STUB_LONGS) return home[(a - IGR_STUB_ADDR) / 4u];
    return 0xDEADBEEFu;
}

void igr_restore(void) {}

int main(int argc, char** argv)
{
    uint32_t i, s = 0;
    if (argc < 3) return 2;
    execdmp = (uint32_t)strtoul(argv[1], NULL, 16);
    for (i = 0; i < IGR_STUB_LONGS; i++) home[i] = 0x2F00u * i + 0x4F22u;
    if (strcmp(argv[2], "zero")) {
        for (i = 0; i + 1 < IGR_STUB_LONGS; i++) s += home[i];
        home[IGR_STUB_LONGS - 1] = IGR_SEAL - s;            /* igrcheck.c om_igr_seal */
        if (!strcmp(argv[2], "broken")) home[17] ^= 0x100u;
    } else memset(home, 0, sizeof home);
    printf("kept %d\n", igr_keep());
    printf("copy %d\n", !memcmp(home, igr_stub_copy, sizeof home));
    for (s = 0, i = 0; i < IGR_STUB_LONGS; i++) s += igr_stub_copy[i];
    printf("sum %08x\n", (unsigned)s);
    printf("vector %08x %08x\n", (unsigned)igr_read_vector(IGR_FLD), (unsigned)igr_read_vector(0x06004000u));
    return 0;
}
