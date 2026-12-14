/* cb_logic.h on the host: one command per input line, one answer per line (test_cb.py).
 *   wire ID DATA                this console's wire pad from an SGL record (hex)
 *   game PAD                    the game's active-low word for a bundle pad (hex)
 *   check SCENE STEPS SUM PADS  the check word (hex)
 *   seats SEED                  START's seed -> the room's seats (hex)
 */
#include <stdio.h>
#include <string.h>

#include "cb_logic.h"

int main(void)
{
    char cmd[32];
    unsigned int a, b, c, d;

    while (scanf("%31s", cmd) == 1) {
        if (!strcmp(cmd, "wire") && scanf("%x %x", &a, &b) == 2)
            printf("%04x\n", (unsigned)cb_wire_of_record((cb_u8)a, (cb_u16)b));
        else if (!strcmp(cmd, "game") && scanf("%x", &a) == 1)
            printf("%04x\n", (unsigned)cb_game_pad((cb_u16)a));
        else if (!strcmp(cmd, "check") && scanf("%x %x %x %x", &a, &b, &c, &d) == 4)
            printf("%08x\n", (unsigned)cb_check((cb_u8)a, (cb_u32)b, (cb_u32)c, (cb_u32)d));
        else if (!strcmp(cmd, "seats") && scanf("%x", &a) == 1)
            printf("%d\n", cb_seed_seats((unsigned long)a));
        else
            printf("?\n");
    }
    return 0;
}
