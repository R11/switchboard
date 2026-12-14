/* Magical Night Dreams - Cotton Boomerang (Japan) T-9906G V1.001: the game's own two-player co-op online, stepped at
 * the end of its frame sync (NOTES.md). The lockstep transport is patches/common/lsnet.h. */

#include "cb_logic.h"

#define B(a) (*(volatile unsigned char *)(a))
#define W(a) (*(volatile unsigned short *)(a))
#define L(a) (*(volatile unsigned long *)(a))

#define GAME_ENTRY 0x06004000                       /* A00.BIN, the first read */
#define HOOK_END   0x0605A000                       /* the overlays' base: the hook, its bss and the save below */
#define MAILBOX    ((volatile unsigned long *)0x06003FF8)      /* [0] session seed, [1] START seed 4C53 <seats> 02 */

#define SYNC_COOK  0x06004A70                       /* the frame sync's pad cook: three mov.l of its words */
#define SYNC_LIT   0x06004B0C                       /* the first one's pool word, read only there */
#define PAD_AND    0x060472A8                       /* per player: the vblank reads ANDed, ORed, raw; cooked */
#define PAD_OR     0x0604B134
#define PAD_RAW    0x06049E9C
#define PAD_COOKED 0x060473A8
#define SGL_PER    0x06037F84                       /* SGL's Smpc_Peripheral: the records' address */
#define GAME       0x0604E770                       /* the game's block: scene +2, players +0x14, the save +0x114 */
#define SCENE      (GAME + 2)
#define FRESH_FN   ((void (*)(void))0x06018A50)
#define VBL_LIT    0x06073FA4                       /* every stage overlay: an object's vblank parity */
#define VBL_COUNT  0x06046EF0

#define BIOS_BUP_INIT (*(void (**)(long, long, long))0x06000358)
#define BIOS_BUP_TBL  (*(unsigned long *)0x06000354)

#define LS_SEATS CB_SEATS
#define LS_PADW  CB_PADW
#define LS_DROP_RESETS
#ifdef HARNESS
#define LS_MB     0x26002800        /* rig/lsharness.py's mailbox, in Aether's stub home (no Aether in the rig) */
#define LS_PADLOG
#endif
#include "lsnet.h"

/* SGL PerDigital as the game reads it: id +0, data +2 (active low), 24 bytes; it scans 30. */
struct cb_per { unsigned char id, ext; unsigned short data; unsigned long rest[5]; };

static struct {
    unsigned long frames;               /* +1 a step: the stages' vblank parity in a session */
    struct cb_per rec[30];              /* a session's records: P1 record 0, P2 record 1, the rest empty */
    unsigned short bupcfg[6];           /* this console's devices from BUP_Init, in a session */
} G;

/* The game's three reads of SGL's records go through this in a session (SGL's own outside one). */
unsigned long hook_per;

static unsigned long ls_hash(void)
{
    const volatile unsigned long *p = (const volatile unsigned long *)GAME;
    unsigned long sum = 0;
    int i;

    for (i = 0; i < 0x44; i++)
        sum += p[i];
    return ls_fold(cb_check(B(SCENE), S.run, sum, L(PAD_COOKED)));
}

/* This console's pad: port 1's first record, else port 2's. */
static cb_u16 local_pad(void)
{
    const volatile struct cb_per *r = *(const volatile struct cb_per **)SGL_PER;
    cb_u16 v = cb_wire_of_record(r[0].id, r[0].data);

    return v ? v : cb_wire_of_record(r[15].id, r[15].data);
}

#define PER_N 3
static const unsigned long per_lits[PER_N] = { 0x060080A0, 0x060080E4, 0x06008110 };
#define TBL_N 10
static const unsigned long tbl_lits[TBL_N] = { 0x06023058, 0x060230A8, 0x06023104, 0x06023180, 0x060231DC,
                                               0x06023234, 0x060232B0, 0x0602330C, 0x06023384, 0x060233B8 };
#define BUP_INIT_LIT 0x06022E8C
static const unsigned short cook_stock[3] = { 0xD526, 0xD627, 0xD727 };
static const unsigned short cook_online[3] = { 0xD026, 0x400B, 0x0009 };   /* mov.l SYNC_LIT,r0; jsr @r0; nop */

extern const char hook_step_entry[];
extern const unsigned long bup_fake[11];
unsigned long hook_bup_tbl;
extern const unsigned long hook_bup_init_ptr;

/* 0 when every word is stock and the game was patched; else the first one that was not (left untouched). */
static unsigned long patch_game(void)
{
    int i;

    for (i = 0; i < 3; i++)
        if (W(SYNC_COOK + 2 * i) != cook_stock[i])
            return SYNC_COOK + 2 * i;
    if (L(SYNC_LIT) != PAD_AND)
        return SYNC_LIT;
    for (i = 0; i < PER_N; i++)
        if (L(per_lits[i]) != SGL_PER)
            return per_lits[i];
    for (i = 0; i < TBL_N; i++)
        if (L(tbl_lits[i]) != 0x06000354UL)
            return tbl_lits[i];
    if (L(BUP_INIT_LIT) != 0x06000358UL)
        return BUP_INIT_LIT;
    L(SYNC_LIT) = (unsigned long)hook_step_entry;
    for (i = 0; i < PER_N; i++)
        L(per_lits[i]) = (unsigned long)&hook_per;
    for (i = 0; i < TBL_N; i++)
        L(tbl_lits[i]) = (unsigned long)&hook_bup_tbl;
    L(BUP_INIT_LIT) = (unsigned long)&hook_bup_init_ptr;
    for (i = 0; i < 3; i++)
        W(SYNC_COOK + 2 * i) = cook_online[i];
    return 0;
}

/* In a session, in the frame sync before it cooks the pads, once per game frame: one lockstep step. The vblank's own
   pad read keeps reading the session's records, so the cook gives each player this step's pad. */
void hook_step(void)
{
    int i;
    cb_u16 p;

    if (!S.armed)
        ls_arm();
    S.local = local_pad();
    ls_leave_watch((S.local & LS_LEAVE) == LS_LEAVE);
    ls_next();
    for (i = 0; i < CB_SEATS; i++) {
        p = cb_game_pad(S.seats ? ls_pad_of(i) : (i ? 0 : S.local));
        G.rec[i].data = p;
        W(PAD_RAW + 2 * i) = p;
        W(PAD_AND + 2 * i) = p;
        W(PAD_OR + 2 * i) = p;
    }
    if (L(VBL_LIT) == VBL_COUNT && W(VBL_LIT - 0x4A) == 0xD112 && W(VBL_LIT - 0x46) == 0xC901)
        L(VBL_LIT) = (unsigned long)&G.frames;
    G.frames++;
    LS_SNAP();
    S.run++;
}

/* In place of init's call of the fresh save (mkcb.py FRESH_LIT), online or not: then the game's own unlock-all
   values (TTL.BIN 0x0606BB5E). */
void hook_fresh(void)
{
    FRESH_FN();
    B(GAME + 0x764) = 2;
    B(GAME + 0x765) = 1;
    B(GAME + 0x767) = 0x7F;
    L(GAME + 0x768) = 0xFFFFFFFFUL;
}

/* The session's save (patches/common/lssave.h): the switchboard stages the host's at SAVE_STAGE, hook_boot moves it
   below the overlays (mkcb.py SAVE_ADDR), and the game's BUP calls reach ls_bup through bup_fake. */
typedef long (*bup4)(long, long, long, long);
#define LS_SAVE_AT   0x06059000
#define LS_SAVE_MAX  0x658
#define LS_SAVE_ON() (S.seats && LS_SAVE->magic == LS_SAVE_MAGIC)
#define LS_SAVE_REAL(op, a, b, c, d) ((bup4)((unsigned long *)BIOS_BUP_TBL)[op])(a, b, c, d)
#include "lssave.h"
#define SAVE_STAGE ((struct ls_save *)0x002FC000)

/* The BIOS's table (*0x06000354), entries 0-10, each passing its index to ls_bup as a fifth argument. */
__asm__(".text\n"
        "_bup_e0: bra 1f\n mov #0,r0\n_bup_e3: bra 1f\n mov #3,r0\n_bup_e4: bra 1f\n mov #4,r0\n"
        "_bup_e5: bra 1f\n mov #5,r0\n_bup_e6: bra 1f\n mov #6,r0\n_bup_e7: bra 1f\n mov #7,r0\n"
        "_bup_e8: bra 1f\n mov #8,r0\n_bup_e10: mov #10,r0\n"
        "1:\n  sts.l pr,@-r15\n  mov.l r0,@-r15\n  mov.l 2f,r0\n  jsr @r0\n  nop\n"
        "  add #4,r15\n  lds.l @r15+,pr\n  rts\n  nop\n"
        "  .align 2\n2: .long _ls_bup\n"
        ".global _bup_fake\n"
        "_bup_fake: .long _bup_e0,_bup_e0,_bup_e0,_bup_e3,_bup_e4,_bup_e5,_bup_e6,_bup_e7,_bup_e8,_bup_e0,_bup_e10\n");

/* The BIOS's own BUP_Init runs in a session too (its table serves the host's write-back), reporting this console's
   devices to G.bupcfg only: the game's wrappers then reach bup_fake. */
static void hook_bup_init(long lib, long work, long cfg)
{
    BIOS_BUP_INIT(lib, work, LS_SAVE_ON() ? (long)G.bupcfg : cfg);
    hook_bup_tbl = LS_SAVE_ON() ? (unsigned long)bup_fake : BIOS_BUP_TBL;
}

const unsigned long hook_bup_init_ptr = (unsigned long)hook_bup_init;

extern unsigned long bss_start[], bss_end[];

static void zero(unsigned long *p, unsigned long *end, unsigned long sp)
{
    for (; p < end; p++)
        if ((unsigned long)p + 0x400 < sp || (unsigned long)p > sp + 0x100)
            *p = 0;
}

/* In place of the IP's jsr to A00.BIN: take START's seed; in a session patch the game, move the shared save out of
   low RAM and zero the RAM the switchboard left. */
void hook_boot(void)
{
    unsigned long sp;
    int i;

    __asm__ volatile("mov r15,%0" : "=r"(sp));
    zero(bss_start, bss_end, sp);
    ls_take_seed(MAILBOX[1]);
    MAILBOX[0] = MAILBOX[1] = 0;            /* a warm reset must not find it again */
    hook_per = SGL_PER;
    LS_SAVE->magic = 0;
    if (S.seats && patch_game())
        S.seats = 0;
    if (S.seats) {
        for (i = 0; i < 30; i++)
            G.rec[i].id = i < CB_SEATS ? 0x02 : 0xFF;
        G.rec[0].data = G.rec[1].data = 0xFFFF;
        hook_per = (unsigned long)&G.rec;   /* the game's reads deref this as SGL's pointer */
        if (SAVE_STAGE->magic == LS_SAVE_MAGIC && SAVE_STAGE->len <= LS_SAVE_MAX)
            ls_save_copy((volatile unsigned char *)LS_SAVE, (const volatile unsigned char *)SAVE_STAGE,
                         8 + (SAVE_STAGE->len ? 36 + SAVE_STAGE->len : 0));
        zero((unsigned long *)HOOK_END, (unsigned long *)0x06100000, sp);
        zero((unsigned long *)0x00200000, (unsigned long *)0x00300000, sp);
    }
    LS_JMP(GAME_ENTRY);
}

/* From the frame sync, which then cooks with r5-r7 as these three: everything else it keeps is callee-saved. */
__asm__(
    ".text\n"
    ".align 2\n"
    ".global _hook_step_entry\n"
    "_hook_step_entry:\n"
    "    sts.l   pr,@-r15\n"
    "    mov.l   1f,r0\n"
    "    jsr     @r0\n"
    "    nop\n"
    "    lds.l   @r15+,pr\n"
    "    mov.l   2f,r5\n"
    "    mov.l   3f,r6\n"
    "    mov.l   4f,r7\n"
    "    rts\n"
    "    nop\n"
    "    .align 2\n"
    "1:  .long   _hook_step\n"
    "2:  .long   0x060472A8\n"
    "3:  .long   0x060473A8\n"
    "4:  .long   0x0604B134\n");
