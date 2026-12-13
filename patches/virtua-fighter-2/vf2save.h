/* The session's save (lssave.h) for hook.c and vf2save_host.c: the header at LS_SAVE_AT, the data at VF2_DATA_AT from
 * hook_boot until the boot reads it into the game's image. The includer defines LS_SAVE_AT, LS_SAVE_ON(),
 * LS_SAVE_REAL() and VF2_DATA_AT. */
#define LS_SAVE_MAX  0x2CA8
#define LS_SAVE_DATA       (vf2_save_data)
#define LS_SAVE_HAS_DATA() (vf2_save_data != 0)
static volatile unsigned char *vf2_save_data;
#include "lssave.h"

#define VF2_SAVE_NAME "VFIGHTER_ON"     /* mkvf2.py SAVE_NAME */
#ifndef VF2_SAVE_BUF
#define VF2_SAVE_BUF  0x0023C000        /* the game's save image (mkvf2.py SAVE_BUF) */
#endif
#define VF2_B_GETDATE 9
#define SAVE_HEAD 44                    /* magic, len, own, BupDir: the part of struct ls_save at LS_SAVE_AT */

/* hook_boot: a session's valid staged block gives its header to LS_SAVE and its data to VF2_DATA_AT. */
static void vf2_take(volatile struct ls_save *stage, int session)
{
    LS_SAVE->magic = 0;
    vf2_save_data = 0;
    if (!session || stage->magic != LS_SAVE_MAGIC || stage->len > LS_SAVE_MAX)
        return;
    ls_save_copy((volatile unsigned char *)LS_SAVE, (const volatile unsigned char *)stage, SAVE_HEAD);
    ls_save_copy((volatile unsigned char *)VF2_DATA_AT, stage->data, stage->len);
    stage->magic = 0;                   /* a warm reset must not find it again */
    vf2_save_data = (volatile unsigned char *)VF2_DATA_AT;
}

/* Every BUP call in a session: only the online save exists, a write of any other file is refused alike on every
   console, GetDate stays the console's own, and the data goes once the boot has read it into the game's image. */
LS_SAVE_ATTR long vf2_bup(long a, long b, long c, long d, long op)
{
    static const unsigned char want[] = VF2_SAVE_NAME;
    const unsigned char *n = (const unsigned char *)b;
    long r;
    int i;

    if (op == VF2_B_GETDATE)
        return LS_SAVE_REAL(op, a, b, c, d);
    if (op == LS_B_WRITE && LS_SAVE_ON())
        for (i = 0; i < (int)sizeof(want); i++)
            if (n[i] != want[i])
                return LS_BUP_FULL;
    r = ls_bup(a, b, c, d, op);
    if (op == LS_B_READ && !r && (unsigned long)c == VF2_SAVE_BUF)
        vf2_save_data = 0;
    return r;
}
