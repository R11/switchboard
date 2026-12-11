/* sbdte.h - the UART divisor of the call this Saturn is on (#20, per-console divisor). Aether writes dte=4|8 to
 * /aether/ONLINE.INI before it dials; a disc reads it before it opens the UART and re-attaches at it, the second try at
 * the other divisor. A disc's own fresh dial is always SB_DTE_DEFAULT (the retail rate). */
#ifndef SBDTE_H
#define SBDTE_H
#include <stdbool.h>
#include <stdint.h>

#define SB_DTE_DEFAULT 8            /* 14400 (1.8432 MHz / 16 / 8) */
#define SB_DTE_FAST    4            /* 28800 */
#define SB_DTE_INI     "/aether/ONLINE.INI"
#define SB_DTE_LINE_MAX 32
enum { SB_DTE_SRC_DEFAULT = 'D', SB_DTE_SRC_FILE = 'F', SB_DTE_SRC_NOFILE = 'N', SB_DTE_SRC_BAD = 'B',
       SB_DTE_SRC_NOSAT = 'S' };
typedef struct { uint16_t div; char src; uint8_t tries; } sb_dte_t;

uint16_t sb_dte_parse(const char *t, int n);              /* the dte= line's 4 or 8; 0: none, or any other value */
uint16_t sb_dte_other(uint16_t div);
/* The caller has the UART open at the hint. hello(): 1 answered, 0 not, -1 the call ended. A second try re-opens at
 * the other divisor (open_at) unless the call ended. Returns the winning try (1, 2) or 0; *used the divisor last used. */
int sb_dte_reattach(uint16_t hint, bool (*open_at)(uint16_t), int (*hello)(void), uint16_t *used);
/* "SBDTE <div> <src> <tries> <pre> <sum>\r\n" (sum: the bytes before its space, mod 256, two hex digits), raw on the
 * call after HELLO; pre: the dialler's pre-dial fields (Aether), 0 from a disc. Returns its length. */
int sb_dte_line(char *out, const sb_dte_t *d, uint16_t pre_fields);
/* Satiator API mode, read SB_DTE_INI, close, back to CD-ROM mode. d->div is SB_DTE_DEFAULT unless the file says. */
void sb_dte_read(sb_dte_t *d);
#endif
