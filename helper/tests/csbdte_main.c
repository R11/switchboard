/* csbdte_main.c - sbdte.c on the host for test_dte.py, which lists the commands. */
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <saturn_io/uart.h>
#include "sbdte.h"
#include "satcmd.h"

static uint16_t s_lock, s_cur;
static int s_ended, s_slow;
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
    if (s_slow) { s_slow--; return 0; }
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

static uint8_t r_lcr = 0x03, r_dll, r_dlm, r_fixed;
static char s_trace[256] = "";
uint8_t saturn_uart_reg_read(const saturn_uart16550_t* u, int reg)
{
    (void)u;
    uint8_t v = reg == SATURN_UART_LCR ? r_lcr : !(r_lcr & 0x80) ? 0x5A
              : reg == SATURN_UART_DLL ? (r_fixed ? 0x0C : r_dll) : reg == SATURN_UART_DLM ? (r_fixed ? 0 : r_dlm) : 0;
    sprintf(s_trace + strlen(s_trace), " r%d=%02X", reg, v);
    return v;
}
void saturn_uart_reg_write(const saturn_uart16550_t* u, int reg, uint8_t v)
{
    (void)u;
    if (reg == SATURN_UART_LCR) r_lcr = v;
    else if (r_lcr & 0x80 && reg == SATURN_UART_DLL) r_dll = v;
    else if (r_lcr & 0x80 && reg == SATURN_UART_DLM) r_dlm = v;
    sprintf(s_trace + strlen(s_trace), " w%d=%02X", reg, v);
}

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
    } else if (argc >= 4 && (!strcmp(argv[1], "reattach") || !strcmp(argv[1], "reattach_ended") ||
                             !strcmp(argv[1], "reattach_slow"))) {
        uint16_t used = 0, hint = (uint16_t)atoi(argv[2]);
        int t;
        s_lock = (uint16_t)atoi(argv[3]);
        s_ended = !strcmp(argv[1], "reattach_ended");
        s_slow = !strcmp(argv[1], "reattach_slow");
        s_cur = hint ? hint : SB_DTE_DEFAULT;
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
    } else if (argc >= 5 && !strcmp(argv[1], "latch")) {
        saturn_uart16550_t u = { 0x25895001u, 4, 1 };
        r_fixed = !strcmp(argv[2], "fixed");
        r_dll = (uint8_t)atoi(argv[3]);
        int ok = sb_dte_latches(!strcmp(argv[2], "none") ? 0 : &u, (uint16_t)atoi(argv[4]));
        printf("latches %d lcr %02X%s\n", ok, r_lcr, s_trace);
    } else return 2;
    return 0;
}
