/* clabclk_main.c - linktest/labclk.c on the host for test_lab: its registers are host bytes (LAB_IO), and
 * tick_quiet() is the polled field edge, as linktest's main.c calls labclk_polled() from it. Prints, after one
 * labclk_next_field() with the interrupt off: how many times tick_quiet ran, and the fields counted.
 * "tpf SPANS": 20 fields of 3730 phi/128 ticks, each with SPANS timed phi/8 spans (labclk_fast) of 40 ticks' worth in
 * it, then the ticks per field x16 labclk_tpf16 reports.
 * "offon": 3 fields with the interrupt, 3 with it off (an irq 0 step), back on, 3 more; the SCU latches a VBlank-IN
 * while it is masked and takes it at once on unmask, as the Saturn's does. Prints the interrupt's field count and
 * the polled one.
 * "race": the interrupt on; VBlank-IN is taken in the 40th tick_quiet just after its TVSTAT read saw no VBlank, and the
 * edge stays visible to the next 3 polls (VBlank lasts ~2.5 ms), then is gone (a probe's sort after labclk_next_field
 * runs far longer). Prints the fields labclk_next_field saw counted by the interrupt and by the polled edge. */
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "linktest/labclk.h"

volatile uint8_t lab_host_io[16];
static unsigned s_calls, s_edge_at = 40;
static uint16_t s_frt;
static int s_offon, s_edge, s_masked = 1, s_race;
static unsigned s_vis;
static unsigned s_polled;
static uint32_t s_ist;
static void (*s_handler)(void);

void lab_host_set_int(uint32_t v, void (*f)(void)) { (void)v; s_handler = f; }
void* lab_host_get_int(uint32_t v) { (void)v; return (void*)s_handler; }
void lab_host_ist(uint32_t keep) { s_ist &= keep; }
void lab_host_chg_mask(uint32_t keep, uint32_t set)
{
    s_masked = (int)((((uint32_t)s_masked & keep) | set) & 1);
    if (!s_masked && (s_ist & 1) && s_handler) { s_ist &= ~1u; s_handler(); }   /* the latched one, at once */
}

static void vblank(void)                /* a field's VBlank-IN: the interrupt, or the latch while masked */
{
    s_edge = 1;
    if (s_masked) s_ist |= 1;
    else if (s_handler) s_handler();
}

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
    if (s_race) {                       /* TVSTAT read first; the interrupt may come just after it */
        s_calls++;
        if (s_vis) {
            s_vis--;
            if (s_edge) { s_edge = 0; s_polled++; labclk_polled(1234); }
        }
        if (s_calls == s_edge_at) { vblank(); s_vis = 3; }
        return;
    }
    if (s_offon) {                      /* main.c's polled edge: g_frames, and labclk_polled */
        if (s_edge) { s_edge = 0; s_polled++; labclk_polled(1234); }
        return;
    }
    if (++s_calls == s_edge_at) labclk_polled(1234);    /* the VBlank edge, the 40th poll from now */
}

static void offon(void)
{
    s_offon = 1;
    labclk_on();
    for (int i = 0; i < 9; i++) {
        if (i == 3) labclk_off();
        if (i == 6) labclk_on();
        vblank();
        tick_quiet();
    }
    printf("%u %u\n", (unsigned)lab_fields, s_polled);
}

static void race(void)
{
    s_race = 1;
    labclk_on();
    s_calls = 0;
    s_polled = 0;
    uint32_t f0 = lab_fields;
    labclk_next_field();
    s_vis = 0;                          /* a probe's work after it, longer than VBlank: the edge is gone */
    printf("%u %u\n", (unsigned)(lab_fields - f0), s_polled);
}

int main(int argc, char** argv)
{
    if (argc > 1 && !strcmp(argv[1], "race")) { race(); return 0; }
    if (argc > 2 && !strcmp(argv[1], "tpf")) { tpf(atoi(argv[2])); return 0; }
    if (argc > 1 && !strcmp(argv[1], "offon")) { offon(); return 0; }
    lab_clk_on = 0;
    labclk_next_field();
    printf("%u %u\n", s_calls, (unsigned)lab_fields);
    return 0;
}
