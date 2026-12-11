/* csbdte_main.c - sbdte.c on the host for test_dte. argv[1]: parse HEX | other DIV | reattach HINT LOCK |
 * reattach_ended HINT LOCK | line DIV SRC TRIES PRE (the line without its CR LF) | read SAT HEX|none|- (the card,
 * through fakes of satcmd.h's calls, each printed). */
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "sbdte.h"
#include "satcmd.h"

static uint16_t s_lock, s_cur;
static int s_ended;
static char s_opens[32] = "";

static bool fake_open(uint16_t d)
{
    s_cur = d;
    sprintf(s_opens + strlen(s_opens), "%s%u", s_opens[0] ? "," : "", (unsigned)d);
    return true;
}

static int fake_hello(void)
{
    if (s_ended) return -1;
    return s_lock && s_cur == s_lock ? 1 : 0;
}

static int f_api;
static char f_file[512];
static int f_len = -1;
int satc_api(void) { printf("api %d\n", f_api); return f_api; }
void satc_cd_mode(void) { printf("cd_mode\n"); }
int satc_str_call(uint8_t op, const char *s, uint16_t flags, uint32_t *out)
{
    (void)flags;
    if (op != 0xA0) return -1;
    printf("open %s\n", s);
    if (f_len < 0) return -4;
    if (out) *out = 3;
    return 0;
}
int satc_call(uint8_t op, uint8_t fd, uint16_t flags, uint32_t len, uint32_t *out)
{
    (void)fd; (void)flags;
    if (op == 0xA3) {
        printf("read %u\n", (unsigned)len);
        if (out) *out = (uint32_t)f_len < len ? (uint32_t)f_len : len;
        return 0;
    }
    if (op == 0xA1) { printf("close\n"); return 0; }
    return -1;
}
int satc_buf_read(void *o, uint32_t len) { printf("buf %u\n", (unsigned)len); memcpy(o, f_file, len); return 0; }

static int unhex(const char *h, char *t)
{
    int n = 0;
    for (; *h && *h != '-' && h[1]; h += 2) { unsigned v; sscanf(h, "%2x", &v); t[n++] = (char)v; }
    return n;
}

int main(int argc, char **argv)
{
    if (argc >= 3 && !strcmp(argv[1], "parse")) {
        char t[256];
        int n = unhex(argv[2], t);
        printf("%u\n", (unsigned)sb_dte_parse(t, n));
    } else if (argc >= 3 && !strcmp(argv[1], "other")) {
        printf("%u\n", (unsigned)sb_dte_other((uint16_t)atoi(argv[2])));
    } else if (argc >= 4 && (!strcmp(argv[1], "reattach") || !strcmp(argv[1], "reattach_ended"))) {
        uint16_t used = 0, hint = (uint16_t)atoi(argv[2]);
        int t;
        s_lock = (uint16_t)atoi(argv[3]);
        s_ended = !strcmp(argv[1], "reattach_ended");
        s_cur = hint == SB_DTE_FAST ? SB_DTE_FAST : SB_DTE_DEFAULT;   /* the caller opened at the hint already */
        t = sb_dte_reattach(hint, fake_open, fake_hello, &used);
        printf("tries %d used %u opens %s\n", t, (unsigned)used, s_opens[0] ? s_opens : "-");
    } else if (argc >= 6 && !strcmp(argv[1], "line")) {
        sb_dte_t d = { (uint16_t)atoi(argv[2]), argv[3][0], (uint8_t)atoi(argv[4]) };
        char out[SB_DTE_LINE_MAX];
        int n = sb_dte_line(out, &d, (uint16_t)atoi(argv[5]));
        printf("%.*s\n", n - 2, out);
    } else if (argc >= 4 && !strcmp(argv[1], "read")) {
        sb_dte_t d;
        f_api = atoi(argv[2]);
        f_len = strcmp(argv[3], "none") ? unhex(argv[3], f_file) : -1;
        sb_dte_read(&d);
        printf("div %u src %c\n", (unsigned)d.div, d.src);
    } else return 2;
    return 0;
}
