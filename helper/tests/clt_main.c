/* clt_main.c - linktest/lt.c on the host for test_linktest.CCodec.
 *   clt_main pack SYNC HEADHEX TOTAL     the packet as hex
 *   clt_main feed < HEX                  each packet's sync, total and head as hex, one a line; then "bad N"
 *   clt_main retry FPS N START [ok]      N failed calls from field START: the fields each wait took (ok: a call
 *                                        that worked between each two) */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "linktest/lt.h"

static int unhex(const char* s, uint8_t* out)
{
    int n = 0;
    for (; s[0] && s[1]; s += 2) { unsigned v; sscanf(s, "%2x", &v); out[n++] = (uint8_t)v; }
    return n;
}

int main(int argc, char** argv)
{
    static uint8_t buf[LT_MAX + 8], head[64];
    static lt_parser_t p;
    if (argc == 5 && !strcmp(argv[1], "pack")) {
        int hl = unhex(argv[3], head);
        int n = lt_pack(buf, (uint8_t)strtol(argv[2], 0, 16), head, hl, atoi(argv[4]));
        for (int i = 0; i < n; i++) printf("%02x", buf[i]);
        printf("\n");
        return 0;
    }
    if (argc == 2 && !strcmp(argv[1], "feed")) {
        int c1, c2;
        while ((c1 = getchar()) != EOF && (c2 = getchar()) != EOF) {
            char t[3] = { (char)c1, (char)c2, 0 };
            if (lt_feed(&p, (uint8_t)strtol(t, 0, 16))) {
                printf("%02x %d ", p.buf[0], p.len);
                for (int i = 0; i < lt_head_len(&p); i++) printf("%02x", lt_head(&p)[i]);
                printf("\n");
            }
        }
        printf("bad %u\n", (unsigned)p.bad);
        return 0;
    }
    if ((argc == 5 || argc == 6) && !strcmp(argv[1], "retry")) {
        uint32_t fps = (uint32_t)atoi(argv[2]), now = (uint32_t)strtoul(argv[4], 0, 0);
        int n = atoi(argv[3]);
        lt_retry_t r;
        lt_retry_ok(&r);
        for (int i = 0; i < n; i++) {
            lt_retry_failed(&r, now, fps);
            uint32_t from = now;
            while (!lt_retry_due(&r, now)) now++;
            printf("%u ", (unsigned)(now - from));
            if (argc == 6) lt_retry_ok(&r);
        }
        printf("\n");
        return 0;
    }
    return 2;
}
