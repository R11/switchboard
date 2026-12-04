/* clabclk_main.c - linktest/labclk.c on the host for test_lab: its registers are host bytes (LAB_IO), and
 * tick_quiet() is the polled field edge, as linktest's main.c calls labclk_polled() from it. Prints, after one
 * labclk_next_field() with the interrupt off: how many times tick_quiet ran, and the fields counted.
 * "tpf SPANS": 20 fields of 3730 phi/128 ticks, each with SPANS timed phi/8 spans (labclk_fast) of 40 ticks' worth in
 * it, then the ticks per field x16 labclk_tpf16 reports. */
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "linktest/labclk.h"

volatile uint8_t lab_host_io[16];
static unsigned s_calls, s_edge_at = 40;
static uint16_t s_frt;

void labclk_test_vblank(void);

static void frt_at(uint16_t t)
{
    s_frt = t;
    lab_host_io[2] = (uint8_t)(t >> 8);
    lab_host_io[3] = (uint8_t)t;
}

static void tpf(int spans)
{
    lab_clk_on = 1;
    frt_at(0);
    labclk_test_vblank();
    labclk_test_vblank();               /* the two fields labclk_on skips */
    (void)labclk_tpf16(1);
    for (int f = 0; f < 20; f++) {
        int slow = 3730;
        for (int s = 0; s < spans; s++) {
            frt_at((uint16_t)(s_frt + 50));
            slow -= 50;
            labclk_fast(1);
            frt_at((uint16_t)(s_frt + 40 * 16));        /* 40 ticks of time at phi/8 */
            slow -= 40;
            labclk_fast(0);
        }
        frt_at((uint16_t)(s_frt + slow));
        labclk_test_vblank();
    }
    printf("%u\n", (unsigned)labclk_tpf16(0));
}

void tick_quiet(void)
{
    if (++s_calls == s_edge_at) labclk_polled(1234);    /* the VBlank edge, the 40th poll from now */
}

int main(int argc, char** argv)
{
    if (argc > 2 && !strcmp(argv[1], "tpf")) { tpf(atoi(argv[2])); return 0; }
    lab_clk_on = 0;
    labclk_next_field();
    printf("%u %u\n", s_calls, (unsigned)lab_fields);
    return 0;
}
