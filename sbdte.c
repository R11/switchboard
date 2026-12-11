/* sbdte.c - see sbdte.h. */
#include <saturn_io/uart.h>
#include "sbdte.h"
#include "satcmd.h"

#define SB_DTE_MAX 96u

uint16_t sb_dte_parse(const char *t, int n)
{
    for (int i = 0; i + 4 < n; i++) {
        if (i && t[i - 1] != '\n') continue;
        if (t[i] != 'd' || t[i + 1] != 't' || t[i + 2] != 'e' || t[i + 3] != '=') continue;
        char c = t[i + 4];
        bool end = i + 5 >= n || t[i + 5] == '\n' || t[i + 5] == '\r';
        return end && (c == '4' || c == '8') ? (uint16_t)(c - '0') : 0;
    }
    return 0;
}

uint16_t sb_dte_other(uint16_t div) { return div == SB_DTE_FAST ? SB_DTE_DEFAULT : SB_DTE_FAST; }

int sb_dte_reattach(uint16_t hint, bool (*open_at)(uint16_t), int (*hello)(void), uint16_t *used)
{
    uint16_t d = hint ? hint : SB_DTE_DEFAULT;
    for (int i = 0; i < 2; i++) {
        if (i && d != SB_DTE_DEFAULT) {
            *used = d = SB_DTE_DEFAULT;
            if (!open_at(d)) return 0;
        }
        *used = d;
        int r = hello();
        if (r > 0) return i + 1;
        if (r < 0) return 0;
    }
    return 0;
}

static __attribute__((noinline)) char *put_u(char *o, unsigned v)
{
    char b[6];
    int n = 0;
    do b[n++] = (char)('0' + v % 10u); while ((v /= 10u) && n < 5);
    while (n) *o++ = b[--n];
    return o;
}

int sb_dte_line(char *out, const sb_dte_t *d, uint16_t pre_fields)
{
    static const char hx[] = "0123456789ABCDEF";
    unsigned sum = 0;
    char *o = out;
    for (const char *p = "SBDTE "; *p;) *o++ = *p++;
    o = put_u(o, d->div);
    *o++ = ' '; *o++ = d->src; *o++ = ' ';
    o = put_u(o, d->tries);
    *o++ = ' ';
    o = put_u(o, pre_fields);
    for (const char *q = out; q < o; q++) sum += (uint8_t)*q;
    *o++ = ' '; *o++ = hx[(sum >> 4) & 15u]; *o++ = hx[sum & 15u];
    *o++ = '\r'; *o++ = '\n';
    return (int)(o - out);
}

void sb_dte_read(sb_dte_t *d)
{
    uint32_t w[SB_DTE_MAX / 4u], h = 0, got = 0;
    d->div = SB_DTE_DEFAULT; d->src = SB_DTE_SRC_NOSAT; d->tries = 0;
    if (!satc_api()) return;                /* satc_api left the CD block in CD-ROM mode */
    d->src = SB_DTE_SRC_NOFILE;
    if (!satc_str_call(0xA0, SB_DTE_INI, 0x01 /* FA_READ */, &h)) {
        uint8_t fd = (uint8_t)h;
        if (!satc_call(0xA3, fd, 0, SB_DTE_MAX, &got) && got && got <= SB_DTE_MAX && !satc_buf_read(w, got)) {
            uint16_t v = sb_dte_parse((const char *)w, (int)got);
            d->src = v ? SB_DTE_SRC_FILE : SB_DTE_SRC_BAD;
            if (v) d->div = v;
        } else d->src = SB_DTE_SRC_BAD;
        (void)satc_call(0xA1, fd, 0, 0, 0);
    }
    satc_cd_mode();                         /* before anything reads the game's files */
}

bool sb_dte_latches(const struct saturn_uart16550 *u, uint16_t div)
{
    if (!u) return true;
    uint8_t lcr = saturn_uart_reg_read(u, SATURN_UART_LCR);
    saturn_uart_reg_write(u, SATURN_UART_LCR, (uint8_t)(lcr | 0x80));
    uint8_t dll = saturn_uart_reg_read(u, SATURN_UART_DLL), dlm = saturn_uart_reg_read(u, SATURN_UART_DLM);
    saturn_uart_reg_write(u, SATURN_UART_LCR, lcr);
    return dll == (uint8_t)div && dlm == (uint8_t)(div >> 8);
}
