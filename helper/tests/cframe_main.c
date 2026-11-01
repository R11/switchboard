/* Host driver for sbframe.c, used by test_sbhelper.py to cross-check it against sbhelper.py.
 *   cframe enc TYPE SEQ BODYHEX   -> stuffed frame, hex
 *   cframe dec < HEX              -> one "TYPE SEQ BODYHEX" line per frame, then "bad N" */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "sbframe.h"

static int unhex(const char* s, uint8_t* out, int max)
{
    int n = 0;
    while (s[0] && s[1] && n < max) {
        unsigned v;
        if (sscanf(s, "%2x", &v) != 1) break;
        out[n++] = (uint8_t)v;
        s += 2;
    }
    return n;
}

int main(int argc, char** argv)
{
    if (argc == 5 && strcmp(argv[1], "enc") == 0) {
        uint8_t body[256], out[SB_FRAME_MAX];
        int n = unhex(argv[4], body, sizeof(body));
        int o = sb_encode((uint8_t)strtoul(argv[2], 0, 0), (uint8_t)strtoul(argv[3], 0, 0), body, n, out);
        for (int i = 0; i < o; i++) printf("%02x", out[i]);
        printf("\n");
        return o ? 0 : 1;
    }
    if (argc == 2 && strcmp(argv[1], "dec") == 0) {
        sb_decoder_t d;
        unsigned v;
        memset(&d, 0, sizeof(d));
        while (scanf("%2x", &v) == 1) {
            if (!sb_dec_feed(&d, (uint8_t)v)) continue;
            printf("%d %d ", sb_type(&d), sb_seq(&d));
            for (int i = 0; i < sb_body_len(&d); i++) printf("%02x", sb_body(&d)[i]);
            printf("\n");
        }
        printf("bad %u\n", (unsigned)d.bad);
        return 0;
    }
    return 2;
}
