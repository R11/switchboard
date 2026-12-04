/* clabclk_main.c - linktest/labclk.c on the host for test_lab: its registers are host bytes (LAB_IO), and
 * tick_quiet() is the polled field edge, as linktest's main.c calls labclk_polled() from it. Prints, after one
 * labclk_next_field() with the interrupt off: how many times tick_quiet ran, and the fields counted. */
#include <stdio.h>
#include <stdint.h>

#include "linktest/labclk.h"

volatile uint8_t lab_host_io[16];
static unsigned s_calls, s_edge_at = 40;

void tick_quiet(void)
{
    if (++s_calls == s_edge_at) labclk_polled(1234);    /* the VBlank edge, the 40th poll from now */
}

int main(void)
{
    lab_clk_on = 0;
    labclk_next_field();
    printf("%u %u\n", s_calls, (unsigned)lab_fields);
    return 0;
}
