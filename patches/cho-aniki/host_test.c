/* cho_logic.h on the host: one command per input line, one answer per line (test_cho.py).
 *   local ST ID HI LO      this console's wire pad from a port record (hex bytes)
 *   game PAD               the game's pad word for a bundle pad (hex)
 *   check MODE SUB P1 P2   the check word (hex)
 *   seats SEED             START's seed -> the room's seats (hex)
 *   movie SEAT PRESSED HELD B2 MINE CNT A4 B4 A8   one seat's movie read -> stop a4 b4 a8 (hex)
 */
#include <stdio.h>
#include <string.h>

#include "cho_logic.h"

int main(void)
{
    char cmd[32];
    unsigned int a, b, c, d, e, f, g, h, i;

    while (scanf("%31s", cmd) == 1) {
        if (!strcmp(cmd, "local") && scanf("%x %x %x %x", &a, &b, &c, &d) == 4)
            printf("%04x\n", (unsigned)cho_local((cho_u8)a, (cho_u8)b, (cho_u8)c, (cho_u8)d));
        else if (!strcmp(cmd, "game") && scanf("%x", &a) == 1)
            printf("%04x\n", (unsigned)cho_game_pad((cho_u16)a));
        else if (!strcmp(cmd, "check") && scanf("%x %x %x %x", &a, &b, &c, &d) == 4)
            printf("%08lx\n", (unsigned long)cho_check((cho_u16)a, (cho_u16)b, (cho_u16)c, (cho_u16)d));
        else if (!strcmp(cmd, "movie") && scanf("%x %x %x %x %x %x %x %x %x", &a, &b, &c, &d, &e, &f, &g, &h, &i) == 9) {
            cho_u16 a4 = (cho_u16)g, b4 = (cho_u16)h, a8 = (cho_u16)i;
            int stop = cho_movie_seat((int)a, (cho_u16)b, (cho_u16)c, (cho_u16)d, (cho_u16)e, (cho_u16)f, &a4, &b4, &a8);
            printf("%d %04x %04x %04x\n", stop, (unsigned)a4, (unsigned)b4, (unsigned)a8);
        } else if (!strcmp(cmd, "seats") && scanf("%x", &a) == 1)
            printf("%d\n", cho_seed_seats((unsigned long)a));
        else
            printf("?\n");
    }
    return 0;
}
