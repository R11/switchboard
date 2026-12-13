/* A session's save in RAM (notes/design.md, Online saves). The hook defines LS_SAVE_AT, LS_SAVE_MAX, LS_SAVE_ON(),
 * LS_SAVE_REAL(op, a, b, c, d) (the console's own BUP call), as needed LS_SAVE_ATTR and LS_B_* (its op numbers, the
 * BIOS table's by default), and routes the game's BUP calls to ls_bup(). */

#define LS_SAVE_MAGIC 0x53415631    /* "SAV1", the switchboard's (xos_launch.c) */
struct ls_save {
    unsigned long magic;
    unsigned short len, own;        /* len 0: no file; own: this console is the host, whose save it is */
    unsigned char dir[36];          /* SBL BupDir: name 12, comment 11, language, date, datasize, blocksize */
    unsigned char data[LS_SAVE_MAX];
};
#define LS_SAVE ((struct ls_save *)(LS_SAVE_AT))
#ifndef LS_SAVE_DATA
#define LS_SAVE_DATA       (LS_SAVE->data)  /* a hook may keep the data apart from the header ... */
#define LS_SAVE_HAS_DATA() 1                /* ... and let it go: writes then keep only the header */
#endif

#ifndef LS_SAVE_ATTR
#define LS_SAVE_ATTR
#endif
#ifndef LS_B_STAT
#define LS_B_STAT    3
#define LS_B_WRITE   4
#define LS_B_READ    5
#define LS_B_DELETE  6
#define LS_B_DIR     7
#define LS_B_SETDATE 10
#endif
#ifndef LS_BE32
#define LS_BE32(p) (*(const unsigned long *)(p))   /* the date stamp: LS_SAVE_AT must be 4-aligned */
#endif
#define LS_BUP_NON       1
#define LS_BUP_FULL      4
#define LS_BUP_NOT_FOUND 5

LS_SAVE_ATTR static int ls_save_named(const unsigned char *want)
{
    int i;

    if (!LS_SAVE->len)
        return 0;
    for (i = 0; i < 11 && want[i]; i++)
        if (want[i] != LS_SAVE->dir[i])
            return 0;
    return 1;
}

LS_SAVE_ATTR static void ls_save_copy(volatile unsigned char *d, const volatile unsigned char *s, int n)
{
    while (n--)
        *d++ = *s++;
}

/* One backup RAM call (a: the device, but for SetDate). In a session every console sees one internal device holding
   only the session's save, and answers alike; a write also goes to the host's own backup RAM, and nowhere else. */
LS_SAVE_ATTR long ls_bup(long a, long b, long c, long d, long op)
{
    unsigned long *tb = (unsigned long *)c, size, n;
    const unsigned char *dir = (const unsigned char *)b;

    if (!LS_SAVE_ON())
        return LS_SAVE_REAL(op, a, b, c, d);
    if (op == LS_B_SETDATE)
        return LS_BE32(LS_SAVE->dir + 24);
    if (a)
        return LS_BUP_NON;
    if (op == LS_B_STAT) {              /* free blocks of a 32 KB device, and bytes, as the BIOS counts them */
        n = 0x1FE;
        if (LS_SAVE->len)
            for (n--, size = LS_SAVE->len + 36; size > 30; n--)
                size = size > 60 ? size - 60 : 0;
        tb[0] = 0x8000;
        tb[1] = 0x200;
        tb[2] = 0x40;
        tb[3] = 58 * n - 30;
        tb[4] = n;
        tb[5] = tb[3] > (unsigned long)b ? (tb[3] - b) >> 6 : 0;
    } else if (op == LS_B_WRITE) {
        size = (unsigned long)dir[28] << 24 | (unsigned long)dir[29] << 16 | dir[30] << 8 | dir[31];
        if (size > LS_SAVE_MAX)
            return LS_BUP_FULL;
        ls_save_copy(LS_SAVE->dir, dir, 36);
        if (LS_SAVE_HAS_DATA())
            ls_save_copy(LS_SAVE_DATA, (const unsigned char *)c, (int)size);
        LS_SAVE->len = (unsigned short)size;
        if (LS_SAVE->own)               /* its answer is the host's alone: every console says 0 */
            LS_SAVE_REAL(op, a, b, c, d);
    } else if (op == LS_B_READ || op == LS_B_DELETE || op == LS_B_DIR) {
        if (!ls_save_named(dir))
            return op == LS_B_DIR ? 0 : LS_BUP_NOT_FOUND;
        if (op == LS_B_READ) {
            if (!LS_SAVE_HAS_DATA())
                return LS_BUP_NOT_FOUND;
            ls_save_copy((unsigned char *)c, LS_SAVE_DATA, LS_SAVE->len);
        }
        else if (op == LS_B_DELETE)
            LS_SAVE->len = 0;
        else if (c < 1)
            return -1;
        else {
            ls_save_copy((unsigned char *)d, LS_SAVE->dir, 36);
            return 1;
        }
    }
    return 0;
}
