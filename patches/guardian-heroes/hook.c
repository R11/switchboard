/* Guardian Heroes (USA) MK-81035 V1.002: online play from the offline six-player multitap read (NOTES.md).
 * The lockstep transport is patches/common/lsnet.h. */

typedef struct {
    unsigned char id, size;
    unsigned short data;            /* active low, as SBL delivers it */
} per_rec;

typedef int (*getper_fn)(per_rec **recs, unsigned char **ports);
typedef void (*step_fn)(void);
typedef int (*load_fn)(const char *name, void *addr);
#define SBL_GETPER ((getper_fn)0x060155C2)
#define PAD_STEP   ((step_fn)0x0600731A)
#define VBI_PLAY   ((step_fn)0x060042DA)
#define VBO_PLAY   ((step_fn)0x0600432E)
#define LOAD_FILE  ((load_fn)0x06009124)
#define NW_FREAD   ((int (*)(void *, int, void *, int))0x06012B94)    /* GFS_NwFread(handle, sectors, buf, bytes) */
#define NW_EXEC    ((int (*)(void *))0x06012E02)                      /* GFS_NwExecOne */
#define NW_STAT    ((void (*)(void *, int *, int *))0x06012D70)       /* GFS_NwGetStat(handle, &mode, &bytes) */
#define RNG_STATE  (*(volatile unsigned long *)0x0601D6A0)
#define FLAGS      (*(volatile unsigned char *)0x0601D6B4)     /* bit 7: this field was a dropped frame */
#define VBLANKS    (*(volatile unsigned long *)0x0601D6B8)     /* the game's timer; mkgh.py removed its vblank-in += 1 */
#define KEYCFG     ((volatile unsigned char *)0x0601DB2C)      /* 6 players x 8 button mappings, from the save */
#define PER_WAIT   (*(volatile unsigned char *)0x0602BF35)     /* pad reads the pad step still skips after a PER init */
#define REC_PTR    (*(per_rec *volatile *)0x0602BE3C)          /* where the pad step reads the records */
#define PORT_PTR   (*(unsigned char *volatile *)0x0602BE40)
#define OVL_BASE   ((unsigned long *)0x06060000)
#define OVL_CLEAR  ((unsigned long *)0x060F8000)               /* CHR.BIN data lives above */
#define DEMO_NAME  ((const char *)0x0601C0B4)                  /* "DEMO.BIN" in 0KRNL's overlay table */
#define MAILBOX    ((volatile unsigned long *)0x06003FF8)      /* [0] session seed, [1] START seed 4C53 <seats> 02 */

#define PLAYERS 6

#define LS_SEATS PLAYERS
#define LS_PADW  2
#define LS_TX_MASKED
#define LS_IO_INLINE
#ifdef HARNESS
#define LS_NO_GUARD                 /* no room beside the mailbox code; the rig has no Aether */
#define LS_MB     0x26002800        /* rig/lsharness.py's mailbox, in IP code nothing runs after boot */
#define LS_PADLOG
#endif
#include "lsnet.h"

static struct {
    unsigned char gap;                                  /* dropped frames since the last step */
    unsigned char framed;                               /* a main-loop frame completed since the last step */
    unsigned char in_vbo;
    unsigned long sent;                                 /* runs whose pad was considered for sending */
    const char *last_ovl;
    per_rec recs[12];
    unsigned char ports[4];
} G;

static unsigned long ls_hash(void)
{
    unsigned long v = RNG_STATE ^ VBLANKS;

    v ^= v >> 16;
    v ^= v >> 8;
    return v ^ v >> 6;
}

/* The session's save (patches/common/lssave.h): the switchboard stages the host's at SAVE_STAGE, hook_boot moves it
   into the IP's security code, and the game's BUP calls (0KRNL.BIN, BUP_CHK.BIN) reach ls_bup through bup_fake. */
#define BIOS_BUP_INIT (*(void (**)(long, long, unsigned short *))0x06000358)
#define BIOS_BUP_TBL  (*(unsigned long *)0x06000354)
typedef long (*bup4)(long, long, long, long);
#define LS_SAVE_AT   0x06002100     /* hook.ld: below the bss */
#define LS_SAVE_MAX  0x488
#define LS_SAVE_ON() (S.seats && LS_SAVE->magic == LS_SAVE_MAGIC)
#define LS_SAVE_REAL(op, a, b, c, d) ((bup4)((unsigned long *)BIOS_BUP_TBL)[op])(a, b, c, d)
#include "lssave.h"
#define SAVE_STAGE ((struct ls_save *)0x002FC000)

extern const unsigned long bup_fake[11];

/* The BIOS's table, entries 0-10: Stat, Write, Read, Delete, Dir and SetDate to ls_bup (their index a fifth
   argument), the rest answer 0. */
__asm__(".text\n"
        "_bup_e0: rts\n mov #0,r0\n"
        "_bup_e3: bra 1f\n mov #3,r0\n_bup_e4: bra 1f\n mov #4,r0\n_bup_e5: bra 1f\n mov #5,r0\n"
        "_bup_e6: bra 1f\n mov #6,r0\n_bup_e7: bra 1f\n mov #7,r0\n_bup_e10: mov #10,r0\n"
        "1:\n  sts.l pr,@-r15\n  mov.l r0,@-r15\n  mov.l 2f,r0\n  jsr @r0\n  nop\n"
        "  add #4,r15\n  lds.l @r15+,pr\n  rts\n  nop\n"
        "  .align 2\n2: .long _ls_bup\n"
        ".global _bup_fake\n"
        "_bup_fake: .long _bup_e0,_bup_e0,_bup_e0,_bup_e3,_bup_e4,_bup_e5,_bup_e6,_bup_e7,_bup_e0,_bup_e0,_bup_e10\n");

unsigned long hook_bup_tbl;         /* the game's table pointer (mkgh.py points its literals for 0x06000354 here) */

/* In place of BUP_Init (literals for 0x06000358): in a session the game sees one internal device, whose calls reach
   bup_fake; the BIOS's own table still serves the host's write-back. */
static void hook_bup_init(long lib, long work, unsigned short *cfg)
{
    BIOS_BUP_INIT(lib, work, cfg);
    hook_bup_tbl = BIOS_BUP_TBL;
    if (LS_SAVE_ON()) {
        hook_bup_tbl = (unsigned long)bup_fake;
        cfg[0] = cfg[1] = 1;
        cfg[2] = cfg[3] = cfg[4] = cfg[5] = 0;
    }
}
void (*const hook_bup_init_ptr)(long, long, unsigned short *) = hook_bup_init;

/* The next run's pad goes up if it must, then that run's bundle is waited for with every interrupt masked. */
static void next_bundle(void)
{
    unsigned long sr = ls_mask_irq();

    ls_poll();
    if (G.sent == S.run) {
        ls_offer();
        G.sent++;
    }
    if (!ls_have())
        ls_wait();
    ls_unmask_irq(sr);
}

/* In place of SBL's per-get, from the vblank-out pad read 0x060072F4 (which calls again while it returns non-zero). */
int hook_getper(per_rec **r, unsigned char **p)
{
    per_rec *was = *r;
    unsigned char *wasp = *p;
    int ret;

    *r = 0;                                 /* SBL only writes the pointers on the calls where it read the ports */
    ret = SBL_GETPER(r, p);
    if (!*r) {
        *r = was;
        *p = wasp;
    } else if (!ret && S.armed) {
        S.local = (*r)[0].size ? (unsigned short)~(*r)[0].data & 0xFFF8 : 0;
    }
    if (!ret && S.armed && PER_WAIT)
        PER_WAIT++;                         /* the caller takes one off per field; in a session it counts steps */
    if (ret || !*r)
        return ret;
    if (!S.armed) {
        VBLANKS++;
        return ret;
    }
    if (FLAGS & 0x80) {
        G.gap++;
    } else {                                /* this frame's step is done: wait here, before the main loop goes on */
        next_bundle();
        if (!S.seats) {
            S.armed = 0;
            return ret;
        }
        G.framed = 1;                       /* only now: a vblank-in latched during the wait preempts us above */
    }
    ls_rx();
    *r = G.recs;
    *p = G.ports;
    return ret;
}

/* In place of the pad step 0x0600731A, called from the gameplay vblank-in once per game step (never during loads). */
void hook_step(void)
{
    short b;
    int i;

    if (!S.armed) {
        PAD_STEP();
        return;
    }
    if (!G.framed)                          /* a vblank-in latched while a stall had interrupts masked: no game frame */
        return;
    G.framed = 0;
    i = G.gap;
    G.gap = 0;
    if (S.run && i < 9)
        S.aux[LS_DROPS] += i;
    next_bundle();                          /* normally already there: the vblank-out before waited for it */
    if (!S.seats) {                         /* the call dropped: the real pads from the next vblank-out on */
        S.armed = 0;
        PAD_STEP();
        return;
    }
    for (i = 0; i < S.seats; i++) {
        b = (short)~ls_pad_of(i);
        if (!(b & 4))                           /* SYNC or ABSENT (a real pad's bit 2 is 0) idles, not START A B C */
            b = -1;
        G.recs[i].data = (unsigned short)b;
    }
    for (i = 0; i < PLAYERS * 8; i++)
        KEYCFG[i] = (unsigned char)(i & 7);     /* the game's default mapping on every console */
    REC_PTR = G.recs;
    PORT_PTR = G.ports;
    VBLANKS++;
    PAD_STEP();
    if (PER_WAIT)
        PER_WAIT--;
    LS_SNAP();
    S.run++;
}

/* In place of the gameplay vblank handlers: in a session a vblank-out releases a frame and the next vblank-in is its
   step; vblanks the SCU held across a masked wait, or a vblank-in inside the vblank-out, never reach the game. */
void hook_vbi(void)
{
    if (S.armed && (G.in_vbo || (!G.framed && (FLAGS & 2))))
        return;
    VBI_PLAY();
}

void hook_vbo(void)
{
    if (S.armed && G.framed && !(FLAGS & 0x80))
        return;
    G.in_vbo = 1;
    VBO_PLAY();
    G.in_vbo = 0;
}

/* In place of the file load in the overlay dispatcher 0x0600443C. The movie player leaves timing-dependent buffers
   behind, which later overlays read uninitialised, so the overlay area is cleared after it. The first overlay after
   the movie (the title) is where a session's lockstep begins: before it, each console answers its own save prompt
   and movie with its own pad. */
int hook_ovl(const char *name, void *addr)
{
    unsigned long *p;
    int i;

    if (G.last_ovl == DEMO_NAME && addr == OVL_BASE) {
        for (p = OVL_BASE; p < OVL_CLEAR; p++)
            *p = 0;
        if (S.seats && !S.armed) {
            for (i = 0; i < 12; i++) {
                G.recs[i].size = i < S.seats ? 2 : 0;
                G.recs[i].data = 0xFFFF;
            }
            G.ports[0] = 0x10;              /* a six-player tap on port 1, nothing on port 2 */
            G.ports[1] = PLAYERS;
            G.ports[2] = 0xF0;
            VBLANKS = 0;                    /* bss the game leaves to power-on RAM: here, the switchboard's */
            G.framed = 1;
            ls_arm();
        }
    }
    G.last_ovl = name;
    return LOAD_FILE(name, addr);
}

/* In place of the GFS_NwFread in the game's background read 0x06009262 (character and stage data in VS, GAME, TVS,
   ST*): in a session the read completes here, as LOAD_FILE's does, so no console spends game steps waiting on its CD. */
int hook_nwfread(void *h, int sectors, void *buf, int bytes)
{
    int ret = NW_FREAD(h, sectors, buf, bytes), mode, got;

    if (S.armed) {
        do {
            NW_EXEC(h);
            NW_STAT(h, &mode, &got);
        } while (mode != 0 && !(mode == 1 && got >= bytes));      /* LOAD_FILE's own test */
    }
    return ret;
}

/* In place of the IP's jsr to 0KRNL.BIN's entry: zero the hook's state, move the session's save out of low RAM, and
   zero the RAM the switchboard and the XBAND boot left, as a cold boot does, since the game reads some RAM it never
   writes. The stack may be in low RAM (the LOADER's launch). */
extern unsigned long bss_start[], bss_end[];        /* hook.ld's _bss_start, _bss_end */

void hook_boot(void)
{
    unsigned long *p, *top = (unsigned long *)0x00300000, sp;

    for (p = bss_start; p < bss_end; p++)
        *p = 0;
    LS_SAVE->magic = 0;
    if (SAVE_STAGE->magic == LS_SAVE_MAGIC && SAVE_STAGE->len <= LS_SAVE_MAX)
        ls_save_copy((volatile unsigned char *)LS_SAVE, (const volatile unsigned char *)SAVE_STAGE, sizeof *LS_SAVE);
    __asm__ volatile("mov r15,%0" : "=r"(sp));
    if (sp >= 0x00200000 && sp < 0x00300000)
        top = (unsigned long *)((sp - 0x400) & ~3UL);
    for (p = (unsigned long *)0x0601D6A4; p < (unsigned long *)0x06100000; p++)
        *p = 0;
    for (p = (unsigned long *)0x00200000; p < top; p++)
        *p = 0;
    ((void (*)(void))0x06004000)();
}

/* In place of the boot's srand(RTC day/hour/second) at 0x06004094: every console in a session seeds alike. */
void hook_srand(unsigned long seed)
{
    if (ls_take_seed(MAILBOX[1]))
        seed = MAILBOX[0];
    MAILBOX[0] = MAILBOX[1] = 0;            /* a warm reset must not find it again */
    RNG_STATE = seed;
}
