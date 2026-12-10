/* igrdiag.h - the in-game-reset diagnostic line to the helper (helper/sbhelper.py IgrDiag): "IGR<kind>", " %08X" per
 * value, " %02X" (the low byte of the sum of every byte before it), CR LF. No byte is a frame's or a lockstep sync, an
 * escape or a '+'. Shared by the switchboard and the hooks (no library calls, no variable shifts, no .rodata). */
#ifndef IGRDIAG_H
#define IGRDIAG_H

#define IGR_DIAG_VALUES 5
#define IGR_DIAG_MAX (4 + 9 * IGR_DIAG_VALUES + 5)

static inline char igr_diag_hex(unsigned int d)
{
    return (char)(d < 10 ? '0' + d : 'A' - 10 + d);
}

/* Writes the line for n (at most IGR_DIAG_VALUES) values into o; returns its length. */
static inline int igr_diag_fmt(char *o, char kind, const unsigned int *v, int n)
{
    int k = 0, i, j;
    unsigned int s = 0, x;

    o[k++] = 'I';
    o[k++] = 'G';
    o[k++] = 'R';
    o[k++] = kind;
    for (i = 0; i < n; i++) {
        o[k++] = ' ';
        for (x = v[i], j = 0; j < 8; j++, x <<= 4)
            o[k++] = igr_diag_hex(x >> 28);
    }
    for (i = 0; i < k; i++)
        s += (unsigned char)o[i];
    o[k++] = ' ';
    o[k++] = igr_diag_hex((s >> 4) & 15);
    o[k++] = igr_diag_hex(s & 15);
    o[k++] = '\r';
    o[k++] = '\n';
    return k;
}

#endif
