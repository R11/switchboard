/* After lssave.h: in a session only the online save exists. A write of any other file (a replay) is refused alike on
 * every console, and BUP's date conversion (GetDate) stays the console's own, a pure function. */

#define FV_SAVE_NAME "FVIPER_ON"    /* mkfv.py SAVE_NAME */
#define FV_B_GETDATE 9

LS_SAVE_ATTR long fv_bup(long a, long b, long c, long d, long op)
{
    static const unsigned char want[] = FV_SAVE_NAME;
    const unsigned char *n = (const unsigned char *)b;
    int i;

    if (op == FV_B_GETDATE)
        return LS_SAVE_REAL(op, a, b, c, d);
    if (op == LS_B_WRITE && LS_SAVE_ON())
        for (i = 0; i < (int)sizeof(want); i++)
            if (n[i] != want[i])
                return LS_BUP_FULL;
    return ls_bup(a, b, c, d, op);
}
