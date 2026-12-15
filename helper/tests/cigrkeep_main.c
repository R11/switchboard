/* cigrkeep_main.c - igrkeep.c on the host for test_igrkeep. argv: the word at 0x0600026C, then "sealed", "broken" or
 * "zero" for the stub home. Prints "kept K", "copy C" (1: the copy equals the home), "sum S" (the copy's sum),
 * "vector V W" (igr_read_vector of 0x00200000 and of 0x06004000), and in hex the IGR diag lines: "line1" (front 1) and
 * "line2" (igr_diag_launch's UART bytes, the read cell set as xos_launch sets it), then "lite R W0 .. W15"
 * (igr_lite_mark's answer and the 16 words it left at the guard's home, 0x060003C0-0x060003FF, filled 0xEEEEEEEE). */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "igrkeep.h"
#include "patches/common/igrdiag.h"

static uint32_t execdmp, cell, home[IGR_STUB_LONGS];
static uint8_t tx[256], lsr = 0x60, quirk;
static int ntx;
static uint32_t lite[16];
const uint32_t igr_lite_stub[IGR_LITE_STUB_LONGS] = { 0x5A000000u, 0x5A000001u, 0x5A000002u, 0x5A000003u, 0x5A000004u,
                                                      0x5A000005u, 0x5A000006u, 0x5A000007u, 0x5A000008u, 0x5A000009u,
                                                      0x5A00000Au, 0x5A00000Bu, 0x5A00000Cu, 0x5A00000Du };

void host_w32(uint32_t a, uint32_t v)
{
    if (a >= IGR_GUARD_ADDR && a < IGR_GUARD_ADDR + 64u) lite[(a - IGR_GUARD_ADDR) / 4u] = v;
    else { fprintf(stderr, "w32 %08x\n", (unsigned)a); exit(3); }
}

uint32_t host_r32(uint32_t a)
{
    if (a == IGR_EXECDMP_CELL) return execdmp;
    if (a == 0x06002270u) return cell;
    if (a >= IGR_STUB_ADDR && a < IGR_STUB_ADDR + 4u * IGR_STUB_LONGS) return home[(a - IGR_STUB_ADDR) / 4u];
    return 0xDEADBEEFu;
}

volatile uint8_t* host_reg8(uint32_t a)
{
    if (a == 0x25895001u && ntx < (int)sizeof tx) return &tx[ntx++];
    if (a == 0x25895015u) return &lsr;
    if (a == 0x2582503Du) return &quirk;
    fprintf(stderr, "reg8 %08x\n", (unsigned)a);
    exit(3);
}

void igr_restore(void) {}

static void hex(const char* what, const void* p, int n)
{
    printf("%s ", what);
    for (int i = 0; i < n; i++) printf("%02x", ((const uint8_t*)p)[i]);
    printf("\n");
}

int main(int argc, char** argv)
{
    uint32_t i, s = 0;
    char line[IGR_DIAG_MAX];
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
    hex("line1", line, igr_diag_keep_line(line, 1));
    cell = igr_read_vector(IGR_FLD);
    igr_diag_launch();
    hex("line2", tx, ntx);
    for (i = 0; i < 16; i++) lite[i] = 0xEEEEEEEEu;
    i = (uint32_t)igr_lite_mark();
    printf("lite %u", (unsigned)i);
    for (i = 0; i < 16; i++) printf(" %08x", (unsigned)lite[i]);
    printf("\n");
    return 0;
}
