/* host_test.c: oasis_logic.h over a host build of lsnet.h as hook.c configures it (2 seats, 2-byte pads), driven by
 * test_oasis.py, one command per line on stdin and one answer line per command on stdout. */
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include "oasis_logic.h"

#define LS_HOST
#define LS_SEATS OS_SEATS
#define LS_PADW  2
#define LS_DROP_RESETS
#define LS_SENDS_SYNC
static unsigned char fifo[4096], tx[64];
static int fifo_head, fifo_tail, ntx;

static unsigned char ls_rd(int r)
{
    if (r == 20)
        return 0x60 | (fifo_head != fifo_tail);
    if (r == 24)
        return 0x80;
    return fifo_head != fifo_tail ? fifo[fifo_tail++] : 0;
}

static void ls_wr(unsigned char v)
{
    if (ntx < (int)sizeof tx)
        tx[ntx++] = v;
}

static int resets;
static void ls_sysres(void);

#include "lsnet.h"

static void ls_sysres(void)
{
    resets++;
    S.st = LS_IDLE;
}

static unsigned long ls_hash(void)
{
    return 0x2A;
}

static os_u8 leave;

/* A memory of the patched words for apply: address -> 16-bit value. */
static os_u32 mem_at[64];
static os_u16 mem_val[64];
static int mem_n;

static os_u16 mem_rd(os_u32 a)
{
    int i;

    for (i = 0; i < mem_n; i++)
        if (mem_at[i] == a)
            return mem_val[i];
    return 0;
}

static void mem_wr(os_u32 a, os_u16 v)
{
    int i;

    for (i = 0; i < mem_n; i++)
        if (mem_at[i] == a)
            mem_val[i] = v;
}

static os_u32 load_addr, load_val;

static os_u32 load_rd(os_u32 a, int size)
{
    if (a != load_addr)
        return 0xDEADBEEF;
    return size == 0 ? load_val >> 24 : size == 1 ? load_val >> 16 : load_val;
}

static void table_of(const char *w, const struct os_patch **t, int *n)
{
    if (!strcmp(w, "low")) {
        *t = os_low;
        *n = OS_N_LOW;
    } else {
        *t = os_krnl;
        *n = OS_N_KRNL;
    }
}

static unsigned hexbytes(const char *p, os_u8 *out, unsigned max)
{
    unsigned n = 0, v;

    while (*p && n < max) {
        while (*p == ' ')
            p++;
        if (sscanf(p, "%2x", &v) != 1)
            break;
        out[n++] = (os_u8)v;
        p += 2;
    }
    return n;
}

int main(void)
{
    char line[4096], cmd[32], w[32];
    unsigned a[8];
    unsigned i, n;

    S.up_run = ~0UL;
    S.lo = LS_NONE;
    while (fgets(line, sizeof line, stdin)) {
        if (sscanf(line, "%31s", cmd) != 1)
            continue;
        if (!strcmp(cmd, "init")) {             /* init <seats>: a new session */
            sscanf(line, "%*s %u", &a[0]);
            memset(&S, 0, sizeof S);
            leave = 0;
            printf("%d\n", ls_take_seed((unsigned long)LS_MAGIC << 16 | a[0] << 8 | LS_PADW));
            ls_arm();
        } else if (!strcmp(cmd, "rx")) {        /* rx <hex>: the helper's bytes */
            const char *p = strchr(line, ' ');
            for (p = p ? p + 1 : line; p[0] && p[1] && p[0] != '\n'; p += 2) {
                sscanf(p, "%2x", &a[0]);
                fifo[fifo_head++] = (unsigned char)a[0];
            }
            while (fifo_tail != fifo_head)
                ls_rx();
            fifo_head = fifo_tail = 0;
            puts("ok");
        } else if (!strcmp(cmd, "seats")) {
            sscanf(line, "%*s %x", &a[0]);
            printf("%u\n", (unsigned)os_seats(a[0]));
        } else if (!strcmp(cmd, "local")) {     /* local <entries> <hex of 4 bytes each> */
            os_u8 tab[48];
            const char *p = line + 6;
            int used;
            sscanf(p, "%u%n", &n, &used);
            hexbytes(p + used, tab, sizeof tab);
            printf("%04x\n", (unsigned)os_local(tab, n));
        } else if (!strcmp(cmd, "entry")) {
            os_u8 e[4];
            sscanf(line, "%*s %x", &a[0]);
            os_entry((os_u16)a[0], e);
            printf("%02x%02x%02x%02x\n", e[0], e[1], e[2], e[3]);
        } else if (!strcmp(cmd, "steppad")) {
            sscanf(line, "%*s %x %x", &a[0], &a[1]);
            n = os_step_pad(&leave, a[0], a[1]);
            printf("%04x %u\n", n, leave);
        } else if (!strcmp(cmd, "step")) {      /* step <acc> <pad>: hook.c's step; the bytes sent | the table */
            os_u8 tab[OS_SEATS * 4], stat[4];
            sscanf(line, "%*s %x %x", &a[0], &a[1]);
            ntx = 0;
            S.local = (ls_pad)os_step_pad(&leave, a[0], a[1]);
            ls_poll();
            ls_offer();
            for (i = 0; i < (unsigned)ntx; i++)
                printf("%02x", tx[i]);
            printf("%s|", ntx ? "" : "-");
            if (ls_have()) {
                os_fill(S.q[S.run % LS_QN], S.seats, tab, stat);
                for (i = 0; i < sizeof tab; i++)
                    printf("%02x", tab[i]);
                S.run++;
            } else {
                printf("-");
            }
            printf("\n");
        } else if (!strcmp(cmd, "spawn")) {
            sscanf(line, "%*s %u %u %u %u %u %u", &a[0], &a[1], &a[2], &a[3], &a[4], &a[5]);
            printf("%u\n", (unsigned)os_spawn_due(a[0], a[2], a[3], a[4]));   /* a[1] 0x06088B11, a[5] 0x060917D5 */
        } else if (!strcmp(cmd, "srand")) {
            sscanf(line, "%*s %u %x %x", &a[0], &a[1], &a[2]);
            printf("%08x\n", (unsigned)os_srand_seed(a[0], a[1], a[2]));
        } else if (!strcmp(cmd, "movie")) {
            sscanf(line, "%*s %x", &a[0]);
            printf("%u\n", (unsigned)os_movie(a[0]));
        } else if (!strcmp(cmd, "movieskip")) {
            sscanf(line, "%*s %x", &a[0]);
            printf("%u\n", (unsigned)os_movie_skip((os_u16)a[0]));
        } else if (!strcmp(cmd, "patches")) {
            const struct os_patch *t;
            int k;
            sscanf(line, "%*s %31s", w);
            table_of(w, &t, &k);
            for (i = 0; i < (unsigned)k; i++)
                printf("%s%08X:%04X:%04X:%u", i ? " " : "", (unsigned)t[i].at, t[i].stock, os_online(&t[i]), t[i].kind);
            printf("\n");
        } else if (!strcmp(cmd, "apply")) {     /* apply <table> <index to spoil or -1>: result, memory changed? */
            const struct os_patch *t;
            int k, bad, r, changed = 0;
            sscanf(line, "%*s %31s %d", w, &bad);
            table_of(w, &t, &k);
            for (mem_n = 0; mem_n < k; mem_n++) {
                mem_at[mem_n] = t[mem_n].at;
                mem_val[mem_n] = mem_n == bad ? (os_u16)(t[mem_n].stock ^ 1) : t[mem_n].stock;
            }
            r = os_apply(t, k, mem_rd, mem_wr);
            for (i = 0; i < (unsigned)k; i++)
                if (mem_val[i] != ((int)i == bad ? (os_u16)(t[i].stock ^ 1) : t[i].stock))
                    changed = 1;
            if (!r)
                for (i = 0; i < (unsigned)k; i++)
                    if (mem_val[i] != os_online(&t[i]))
                        changed = 2;
            printf("%d %s\n", r, changed == 1 ? "changed" : changed ? "partly" : "same");
        } else if (!strcmp(cmd, "trapfind")) {
            const struct os_patch *t;
            int k;
            sscanf(line, "%*s %31s %x", w, &a[0]);
            table_of(w, &t, &k);
            printf("%d\n", os_trap_find(t, k, a[0]));
        } else if (!strcmp(cmd, "load")) {      /* load <op> <address in Rm> <32 bits there>: Rn after */
            os_u32 r[16];
            sscanf(line, "%*s %x %x %x", &a[0], &a[1], &a[2]);
            for (i = 0; i < 16; i++)
                r[i] = 0x11111111u * i;
            load_addr = a[1];
            load_val = a[2];
            r[(a[0] >> 4) & 15] = a[1];
            os_load((os_u16)a[0], r, load_rd);
            printf("r%u=%08x\n", (a[0] >> 8) & 15, (unsigned)r[(a[0] >> 8) & 15]);
        } else if (!strcmp(cmd, "bup")) {       /* bup <on> <op> <name or -> <own> */
            static const char *const names[] = { "real", "shared", "none", "drop", "hostwrite" };
            char name[16] = { 0 };
            sscanf(line, "%*s %u %u %15s %u", &a[0], &a[1], name, &a[2]);
            if (!strcmp(name, "-"))
                name[0] = 0;
            printf("%s\n", names[os_bup_route(a[0], a[1], (const os_u8 *)name, a[2])]);
        } else if (!strcmp(cmd, "bootzero")) {  /* bootzero <sp>: hook_boot's zero ranges */
            os_u32 lo, hi;
            sscanf(line, "%*s %x", &a[0]);
            for (i = n = 0; os_zero_range(i, a[0], &lo, &hi); i++)
                if (lo < hi)
                    printf("%s%08X-%08X", n++ ? " " : "", (unsigned)lo, (unsigned)hi);
            printf("%s\n", n ? "" : "-");
        } else if (!strcmp(cmd, "hash")) {
            sscanf(line, "%*s %x %x %x", &a[0], &a[1], &a[2]);
            printf("%02x\n", (unsigned)(os_hash(a[0], a[1], a[2]) & 0x3F));
        } else {
            printf("? %s\n", cmd);
        }
        fflush(stdout);
    }
    return 0;
}
