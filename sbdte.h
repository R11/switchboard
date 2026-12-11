/* sbdte.h - the UART divisor of the call this Saturn is on: the dte= hint in /aether/ONLINE.INI, the re-attach policy
 * and the SBDTE line. A disc's own dial is always SB_DTE_DEFAULT. */
#ifndef SBDTE_H
#define SBDTE_H
#include <stdbool.h>
#include <stdint.h>

#define SB_DTE_DEFAULT 8            /* 14400 */
#define SB_DTE_FAST    4            /* 28800 */
#define SB_DTE_INI     "/aether/ONLINE.INI"
#define SB_DTE_LINE_MAX 32
enum { SB_DTE_SRC_DEFAULT = 'D', SB_DTE_SRC_FILE = 'F', SB_DTE_SRC_NOFILE = 'N', SB_DTE_SRC_BAD = 'B',
       SB_DTE_SRC_NOSAT = 'S', SB_DTE_SRC_UNLATCHED = 'U' };
typedef struct { uint16_t div; char src; uint8_t tries; } sb_dte_t;

uint16_t sb_dte_parse(const char *t, int n);              /* 4 or 8; 0: no dte= line, or another value */
uint16_t sb_dte_other(uint16_t div);                       /* 8 for 4, else 4: the only other rate a call can have */
/* The UART is open at the hint (0: SB_DTE_DEFAULT). Try 2 is always at SB_DTE_DEFAULT: never faster than the hint.
 * hello(): 1 answered, 0 not, -1 the call ended. Returns the winning try (1, 2) or 0; *used: the divisor last tried. */
int sb_dte_reattach(uint16_t hint, bool (*open_at)(uint16_t), int (*hello)(void), uint16_t *used);
/* "SBDTE <div> <src> <tries> <pre> <sum>\r\n", sum: the bytes before its space mod 256 in hex. Returns its length. */
int sb_dte_line(char *out, const sb_dte_t *d, uint16_t pre_fields);
/* Satiator API mode, read SB_DTE_INI, back to CD-ROM mode. d->div is SB_DTE_DEFAULT unless the file says. */
void sb_dte_read(sb_dte_t *d);
/* 0 when the UART's divisor latch does not read back div (the MiSTer core's): no divisor can garble that call, so the
 * hint is not worth a Satiator knock. Leaves LCR as it was. */
struct saturn_uart16550;
bool sb_dte_latches(const struct saturn_uart16550 *u, uint16_t div);
#endif
