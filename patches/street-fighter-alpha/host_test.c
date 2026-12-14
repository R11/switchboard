/* sfa_logic.h on the host: one command per input line, one answer per line (test_sfa.py).
 *   wire TYPE SIZE HI LO        this console's wire pad from a peripheral entry (hex)
 *   game PAD                    the game's held word for a bundle pad (hex)
 *   block W0 W1 W2 W3 PAD       a player's four words after a step (hex)
 *   check STEPS STATE PADS      the check word (hex)
 *   seats SEED                  START's seed -> the room's seats (hex)
 */
#include <stdio.h>
#include <string.h>

#include "sfa_logic.h"

int main(void)
{
    char cmd[32];
    unsigned int a, b, c, d, e;
    sfa_u16 w[4];

    while (scanf("%31s", cmd) == 1) {
        if (!strcmp(cmd, "wire") && scanf("%x %x %x %x", &a, &b, &c, &d) == 4)
            printf("%04x\n", (unsigned)sfa_wire_of_entry((sfa_u8)a, (sfa_u8)b, (sfa_u8)c, (sfa_u8)d));
        else if (!strcmp(cmd, "game") && scanf("%x", &a) == 1)
            printf("%04x\n", (unsigned)sfa_game_pad((sfa_u16)a));
        else if (!strcmp(cmd, "block") && scanf("%x %x %x %x %x", &a, &b, &c, &d, &e) == 5) {
            w[0] = (sfa_u16)a, w[1] = (sfa_u16)b, w[2] = (sfa_u16)c, w[3] = (sfa_u16)d;
            sfa_block(w, (sfa_u16)e);
            printf("%04x %04x %04x %04x\n", w[0], w[1], w[2], w[3]);
        } else if (!strcmp(cmd, "check") && scanf("%x %x %x", &a, &b, &c) == 3)
            printf("%08x\n", (unsigned)sfa_check((sfa_u32)a, (sfa_u32)b, (sfa_u32)c));
        else if (!strcmp(cmd, "seats") && scanf("%x", &a) == 1)
            printf("%d\n", sfa_seed_seats((unsigned long)a));
        else
            printf("?\n");
    }
    return 0;
}
