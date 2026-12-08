/* ccombo_main.c - smpcpad.c's pad_combo on the host for test_combo: reads "FRAME HELD" pairs (hex held) from stdin,
 * prints the frame of each fire. */
#include <stdio.h>

#include "smpcpad.h"

int main(void)
{
    unsigned f, held;
    while (scanf("%u %x", &f, &held) == 2)
        if (pad_combo((uint16_t)held, f)) printf("%u\n", f);
    return 0;
}
