/* Three Dirty Dwarves (USA), three players online, from the retail disc: the hook sites, game addresses and rules of
 * LikeAGFeld's Three Dirty Dwarves XBAND port (val10-val12, BSD-3-Clause), on the lockstep transport
 * (patches/common/lsnet.h). Offline it is the stock game with the port's allocation guard. */
#include "tdd3_logic.h"

#define LS_SEATS 3                  /* T3_SEATS */
#define LS_PADW  2
#define LS_TX_MASKED
#define LS_KEEPALIVE
#define LS_DROP_RESETS
#define LS_READ2
#include "lsnet.h"
#include "ls_vbl.h"

typedef unsigned char  u8;
typedef unsigned short u16;
typedef unsigned int   u32;
typedef int            s32;
typedef short          s16;

#define REG8(a)  (*(volatile u8 *)(a))
#define REG16(a) (*(volatile u16 *)(a))
#define REG32(a) (*(volatile u32 *)(a))

/* START's seed at 0x060FC0FC, the session seed before it (mkdisc.py --mailbox 060FC0FC), below the hook. */
#define MAILBOX     ((volatile u32 *)0x060FC0F8UL)

/* hook_boot is linked in .text2 (TDDIP.BIN's tail, 0x06003400), the rest at 0x060FC100: the CD load leaves .text and
 * .data after 0BOOT.DAT, in 0BOOT's own bss. */
#define T2 __attribute__((section(".text2"), noinline, used))
#define XB_CT(a)         ((a) | 0x20000000UL)   /* cache-through: the CD wrote it */
#define TDD_BOOT         0x06010000UL           /* 0BOOT.DAT's entry, where the retail AIP jumps */
#define TDD_IMAGE_SRC    0x0604B708UL
extern u32 hook_start[], image_end[];           /* hook.ld _hook_start, _image_end */

#define IER 4                                          /* lsnet.h's 16550, registers 4 bytes apart */
#define LCR 12
#define MCR 16
#define BIOS_SETUINT (*(void (*volatile *)(u32, void *))0x06000300UL)
#define FRT_FRCH     (*(volatile u8 *)0xFFFFFE12UL)    /* SH-2 free-running counter: read H, then L (via TEMP) */
#define FRT_FRCL     (*(volatile u8 *)0xFFFFFE13UL)
#define FRT_TCR      (*(volatile u8 *)0xFFFFFE16UL)    /* CKS1-0: phi/8, /32, /128, external */
#define FIELD_TICKS8 55983u     /* FRC ticks a field at phi/8: 26.8435 MHz / 8 / 59.94 */
#define UART_VECTOR  0x5Cu      /* the A-bus vector the XBAND hand-off left set */

/* ------------------------------------------------------ game addresses (measured on the original disc) --- */
#define TDD_FRAME_SYNC   0x06040AACUL  /* frame sync, once per frame by 0x0602E830 */
#define TDD_FSINIT       0x06034624UL  /* GFS_Init wrapper (main, SR masked) */
#define TDD_LOAD         0x060347FCUL  /* load-by-name(r4 = name, r5 = dest) */
#define TDD_VBL_HANDLER  0x0602E910UL  /* the game's VBLANK-IN handler (SYS_SETUINT 0x40) */
#define TDD_DUK_VBL      0x060604E0UL  /* DUKSEGA.BIN's own VBLANK-IN handler */
#define TDD_POST_VIDEO   0x060315D4UL  /* first call after the video returns */
#define TDD_PARSER       0x0602EC14UL  /* SMPC INTBACK result parser (in the SMPC ISR) */
#define TDD_VBLCNT       0x0605870CUL  /* free-running VBL counter */
#define TDD_VBLCNT_POOL  0x0602E95CUL  /* the ISR's only pointer to it */
#define TDD_RNG_STATE    0x0604B6BCUL
#define TDD_PAD_SRC      0x06058710UL  /* u8 [3] */
#define TDD_PAD_EDGE     0x06058720UL  /* u16[3] */
#define TDD_PAD_HELD     0x06058728UL  /* u16[3] */
#define TDD_PAD_COUNT    0x0605872EUL  /* u8 */
#define TDD_PAD_ANY      0x06058736UL  /* u8 */
#define TDD_PAD_CHANGED  0x06058737UL  /* u8 sticky count-changed flag */
#define TDD_BUP_VECTOR   0x06000354UL
#define TDD_PAD_RESET    0x0602E9B0UL
#define TDD_ENDING_PC    0x06028DACUL  /* return address of the LOGO load after the ending video */
#define TDD_BIOS_EXECDMP 0x0600026CUL
#define TDD_PAUSE_SOUND  0x060351CCUL
#define TDD_DEMO_FLAG    0x06051CDAUL
#define TDD_CONTINUE     0x0602AD80UL
#define TDD_EXIT_REQUEST 0x0602A4FCUL
#define TDD_PLAYERS      0x06051BB0UL
#define TDD_FADE0        0x06058CA8UL
#define TDD_FADE1        0x06058CC4UL
#define TDD_PAUSE_FLAG   0x06051B90UL
#define TDD_EXIT_WORD    0x06051CD8UL  /* s16: the scene-exit request (0x0602A4FC writes it and the main state) */
#define TDD_MAIN_STATE   0x06051F40UL  /* u8: main's next state after a scene exit (0 CONTINUE, 1 next stage) */
#define TDD_STAGE_INDEX  0x06051D98UL  /* s32 */
#define TDD_GFS_NWEXECONE 0x06037AFCUL
#define TDD_GFS_NWGETSTAT 0x06037A50UL
#define TDD_STR_STOP     0x06034CA0UL
#define TDD_STR_SERVER   0x06034A28UL
#define TDD_STR_BUSY     0x0605A7B4UL
#define TDD_LOAD_SIZE    0x0605A7ACUL
#define TDD_BUSY_POOL    0x06021844UL  /* state-3 literal holding 0x0605A7B4 */
#define TDD_MEM_MALLOC   0x06041F84UL  /* SBL MEM_Malloc(size) */
#define TDD_NPADS        3u
#define TDD_VBL_PER_FRAME 1u           /* the VBL counter moves one per step */
#define TDD_NWEXEC_MAX_VBL 1800u       /* a CD read stuck 30 s: this console stops (its helper drops the seat) */
#define TDD_RNG_SEED     0xAA55AA55UL  /* the game's own seed (0x06028A84, 0x0602A092, LOGO 0x0606151E) */

typedef void (*fn0)(void);
typedef u32 (*fn4)(u32, u32, u32, u32);

/* Game routines through volatile pointers: never a constant cast at the call. */
static fn0 volatile const g_sync = (fn0)TDD_FRAME_SYNC;
static fn4 volatile const g_fsinit = (fn4)TDD_FSINIT;
static fn4 volatile const g_load = (fn4)TDD_LOAD;
static fn0 volatile const g_vbl = (fn0)TDD_VBL_HANDLER;
static fn0 volatile const g_dukvbl = (fn0)TDD_DUK_VBL;
static fn4 volatile const g_postvideo = (fn4)TDD_POST_VIDEO;
static u32 (*volatile const g_parser)(void) = (u32 (*)(void))TDD_PARSER;
static fn0 volatile const g_padreset = (fn0)TDD_PAD_RESET;
static fn0 volatile const g_pausesnd = (fn0)TDD_PAUSE_SOUND;
static fn4 volatile const g_continue = (fn4)TDD_CONTINUE;
static fn4 volatile const g_exitreq = (fn4)TDD_EXIT_REQUEST;
static s32 (*volatile const g_nwexec)(u32) = (s32 (*)(u32))TDD_GFS_NWEXECONE;
static void (*volatile const g_nwstat)(u32, tl_s32 *, tl_s32 *) = (void (*)(u32, tl_s32 *, tl_s32 *))TDD_GFS_NWGETSTAT;
static fn0 volatile const g_strstop = (fn0)TDD_STR_STOP;
static fn0 volatile const g_strserver = (fn0)TDD_STR_SERVER;
static s32 (*volatile const g_ldexec)(u32) = (s32 (*)(u32))TDD_GFS_NWEXECONE;   /* the sync read loop's call */

/* Every entry the game (SHC-built) calls saves MACH, MACL and PR, calls the C body with r4-r7 untouched and returns
 * its r0. */
__asm__("\t.text\n\t.align 2\n"
        "_tdd_thunk_common:\n"
        "\tsts.l mach,@-r15\n\tsts.l macl,@-r15\n\tsts.l pr,@-r15\n"
        "\tjsr @r0\n\tnop\n"
        "\tlds.l @r15+,pr\n\tlds.l @r15+,macl\n"
        "\trts\n\tlds.l @r15+,mach\n");
#define TDD_THUNK(name, body)                                   \
    __asm__("\t.text\n\t.align 2\n\t.global _" #name "\n"       \
            "_" #name ":\n"                                     \
            "\tmov.l 1f,r0\n\tbra _tdd_thunk_common\n\tnop\n"   \
            "\t.align 2\n1:\t.long _" #body "\n")

/* ------------------------------------------------------------- boot ---- */

/* Called by the retail AIP (TDDIP.BIN +0xE48) in place of 0BOOT: copy the hook to 0x060FC100 before 0BOOT's bss clear
 * takes it, zero what val12's stub zeroed and the image's transit (t3_zero_range), enter 0BOOT. No calls before the
 * copy; nothing below 0x06004000 (the IP, Aether's guard and stub) is written. */
void T2 hook_boot(void)
{
    const volatile u32 *s = (const volatile u32 *)XB_CT(TDD_IMAGE_SRC);
    volatile u32 *d = (volatile u32 *)hook_start, *p;
    void (*volatile g_boot)(void) = (void (*)(void))TDD_BOOT;
    u32 i, lo, hi, sp;

    while (d < (volatile u32 *)image_end)
        *d++ = *s++;
    __asm__ volatile("mov r15,%0" : "=r"(sp));
    for (i = 0; t3_zero_range(i, (u32)image_end, sp, &lo, &hi); i++)
        for (p = (volatile u32 *)lo; p < (volatile u32 *)hi; p++)
            *p = 0;
    g_boot();
}

/* ------------------------------------------------------------ state ---- */

volatile u32 t_active;             /* in a lockstep session: the word the R1 asm reads */
static struct tl_state tl;         /* exchanged pad state (tdd_logic.h) */
static u32 t_seed, t_sseed;        /* START's seed and the session seed, from the mailbox */
static u32 t_seats;                /* seats from START's seed: 0 offline */
static u32 t_present;              /* seats with a console: their players have a pad */
static u32 t_tried;                /* bring-up done (first frame hook) */
static u32 t_cnt_owned;            /* the VBL-counter pointer is swapped */
static volatile u32 t_gate;        /* the SMPC ISR restores the exchanged block */
static volatile u32 t_scratch;     /* the game's VBL ISR counts here once the counter is lockstepped */
volatile u32 t_fields;             /* VBL-IN count (the hook's own clock) */
static volatile u32 t_in_wait;     /* the main context is in ls_wait: the VBL does no UART work */
static volatile u16 t_local, t_acc; /* this console's pad (game format): the last parse, and every press since a step */
static volatile u8 t_together;     /* a parse since the last step held St A C B together */
static u32 t_hash;                 /* this step's check word, for ls_hash */
static u32 t_in_video, t_inj;      /* the DUKSEGA bracket; Start bits injected for a skipped INTRO */
volatile u32 t_fatal_code, t_fatal_detail;
volatile u32 tdd_fstep_ok;         /* R1: written and read inside one VBL-IN */
static struct t3_clk t_clk;        /* the masked-field clock (the FRC) */
static u32 t_step_field;           /* t_fields at the last step's end: the pause loops step once a field */
volatile u32 t_ld_cur, t_ld_max;   /* masked fields since the last load-by-name began, the most in any */
extern const u32 tdd_busy0;        /* cdgate: always 0 (below) */

/* Concurrency: the main context's lsnet calls run masked, except ls_wait, during which the VBL leaves the UART alone. */

static u32 __attribute__((unused)) get_sr(void)
{
    u32 sr;
    __asm__ volatile("stc sr,%0" : "=r"(sr));
    return sr;
}

static void uart_wr(int r, u8 v)
{
    LS_UART[r] = v;
    LS_QUIRK = 0;
}

#ifdef DIAG
/* Bench only: why the console left the session (2 the ending, 3 CONTINUE No), held a moment before the reset. */
volatile u32 t_dbg_why;
#define WHY(n) (t_dbg_why = (n), dbg_hold())
static void dbg_hold(void)
{
    volatile u32 i;
    for (i = 0; i < 3000000u; i++)
        ;
}
#else
#define WHY(n) ((void)0)
#endif

/* This console cannot go on (a CD read that never ends, a BUP entry nobody calls): stop here, masked and silent; its
 * helper hears nothing and the host plays the seat as an idle pad. */
static void __attribute__((noinline, noreturn)) fatal(u32 code, u32 detail)
{
    t_fatal_code = code;
    t_fatal_detail = detail;
    ls_mask_irq();
    for (;;)
        ;
}

/* The game ends for everyone at this run (the ending, CONTINUE's No: both from bundles): SMPC SYSRES. */
static void __attribute__((noreturn)) t_end(void)
{
    ls_sysres();
}

/* The RNG state, and once the counter is lockstepped the counter, both fade counters, the pause flag and the exit
 * timer (no RNG draw). */
static u32 check_word(void)
{
    u32 w = REG32(TDD_RNG_STATE);

    if (t_cnt_owned) {
        const volatile s16 *f = (const volatile s16 *)TDD_FADE0;
        w = tl_check_word(w, 1, REG32(TDD_VBLCNT), (u32)f[0], (u32)f[(TDD_FADE1 - TDD_FADE0) / 2],
                          REG8(TDD_PAUSE_FLAG), (u32)*(const volatile s16 *)TDD_EXIT_WORD);
    }
    return w;
}

/* What a step's first packet carries as its hash: the check word staged by ls_step, folded (lsnet takes 6 bits). */
static unsigned long ls_hash(void)
{
    u32 v = t_hash;

    v ^= v >> 16;
    v ^= v >> 8;
    return v;
}

/* ------------------------------------------------------------- VBL ---- */

/* Every field, from the game's VBL-IN (through tdd_vbl) or DUKSEGA's (through tdd_duk_vbl). */
static void vbl_core(void)
{
    t_fields++;
    if (t_active)
        ls_leave_watch((t_local & LS_LEAVE) == LS_LEAVE);
    if (!t_active || t_in_wait)
        return;
    ls_rx();                        /* the 16-byte FIFO, once a field */
    ls_keepalive();                 /* alive while it loads or plays a video: an old run's STALL */
}

/* V-Blank-OUT, before the game's: the field's second read. */
void ls_vbl_core(void)
{
    if (t_active && !t_in_wait)
        ls_vbl_read2();
}

void tdd_vbl_c(void)
{
    vbl_core();
    g_vbl();
}

void tdd_duk_vbl_c(void)
{
    vbl_core();
    g_dukvbl();
}

/* Where the VBL interrupt may be masked (the sync read loop, the paced pause step): masked, the fields the FRC says
 * went by get the VBL's work here; the FIFO is read at every masked poll. Unmasked, the VBL interrupt counts. */
static void poll_field(void)
{
    u32 sr = ls_mask_irq(), n, frc, cks;

    if ((sr & 0xF0u) == 0xF0u && t_active) {
        frc = (u32)FRT_FRCH << 8;
        frc |= FRT_FRCL;
        cks = FRT_TCR & 3u;
        n = t3_masked_fields(&t_clk, frc, 1, !cks ? FIELD_TICKS8 : cks == 1u ? FIELD_TICKS8 / 4u : cks == 2u ? FIELD_TICKS8 / 16u : 0u);
        ls_rx();
        while (n--) {
            if (++t_ld_cur > t_ld_max)
                t_ld_max = t_ld_cur;
            vbl_core();
        }
    } else {
        t3_masked_fields(&t_clk, 0, 0, 0);
    }
    ls_unmask_irq(sr);
}

/* --------------------------------------------------------- pad block ---- */

static void block_read(struct tl_block *b)
{
    u32 i;
    for (i = 0; i < TDD_NPADS; i++) {
        b->held[i] = REG16(TDD_PAD_HELD + 2 * i);
        b->src[i] = REG8(TDD_PAD_SRC + i);
    }
    b->count = REG8(TDD_PAD_COUNT);
}

/* The one writer of the game's block online: caller masks, or is the SMPC ISR. */
static void __attribute__((noinline)) put_x(u32 chg)
{
    const struct tl_block *b = &tl.x;
    u32 i;
    for (i = 0; i < TDD_NPADS; i++) {
        REG16(TDD_PAD_HELD + 2 * i) = b->held[i];
        REG16(TDD_PAD_EDGE + 2 * i) = b->edge[i];
        REG8(TDD_PAD_SRC + i) = b->src[i];
    }
    REG8(TDD_PAD_COUNT) = b->count;
    REG8(TDD_PAD_ANY) = b->any;
    REG8(TDD_PAD_CHANGED) = (u8)chg;
}

static void __attribute__((noinline)) commit(u32 raise_chg)
{
    u32 sr = ls_mask_irq();
    put_x(raise_chg ? 1u : REG8(TDD_PAD_CHANGED));
    ls_unmask_irq(sr);
}

/* The parser the SMPC ISR calls (SR.I = 15): the native parse is this console's pad (no lsnet state here); online
 * the exchanged block goes back over it. */
u32 tdd_parse_c(void)
{
    struct tl_block b;
    tl_u32 pres[2], btn[2];
    u8 chg = REG8(TDD_PAD_CHANGED);
    u32 n = g_parser();
    u16 p;

    block_read(&b);
    tl_capture(&b, pres, btn);
    p = t3_local(pres, btn);
    t_local = p;
    t_acc |= p;
    if (t_active && t3_leave_parse(p))
        t_together = 1;                         /* our player leaves: the step's pad carries St A C B (LEAD 0x80) */
    if (t_gate)
        put_x(chg);
    return n;
}

/* 0x0602E9B0 pad-block reset (LOGO, DUKSEGA): online the exchanged block is put back in the same frame. */
void tdd_padreset_c(void)
{
    g_padreset();
    if (t_gate)
        commit(tl_reset_chg(&tl));
}

static void players_auto(void)
{
    u32 v = tl_players_value(1, REG8(TDD_DEMO_FLAG), tl.x.count);
    if (v)
        REG8(TDD_PLAYERS) = (u8)v;
}

/* ------------------------------------------------------------ session -- */

/* The game's VBL ISR counts into t_scratch; the real counter moves once per step, from 0 on every console. */
static void counter_take(void)
{
    u32 sr = ls_mask_irq();
    if (REG32(TDD_VBLCNT_POOL) != TDD_VBLCNT) {
        ls_unmask_irq(sr);
        fatal(0xD6013DD1UL, REG32(TDD_VBLCNT_POOL));
    }
    t_scratch = REG32(TDD_VBLCNT);
    REG32(TDD_VBLCNT_POOL) = (u32)&t_scratch;
    REG32(TDD_VBLCNT) = 0;
    t_cnt_owned = 1;
    ls_unmask_irq(sr);
}

/* At the first frame hook (LOGO's title loop, where the VBL provably runs): what each console's boot left (the
 * counter, the RNG, the pads) is set alike. LOGO(1) has already read the host's record on every console (ls_bup). */
static void session_start(void)
{
    u32 sr;

    t_present = (1u << t_seats) - 1;
    counter_take();
    REG32(TDD_RNG_STATE) = t_sseed ? t_sseed : TDD_RNG_SEED;    /* the session seed, the same on every seat */
    tl_reset(&tl);
    tl_zero_edges(&tl);
    commit(0);
    t_gate = 1;
    sr = ls_mask_irq();
    ls_take_seed(t_seed);
    ls_arm();
    t_acc = 0;
    t_together = 0;
    ls_unmask_irq(sr);
    t_active = 1;
}

#ifdef DIAG
/* Bench only (test_tdd3.py checks the shipped image has none of it): an op and a run written into every console
 * ahead of time land in that run's step everywhere. 1: the stage is won, 0x0602A4FC(60, 1); 2: (60, 0), CONTINUE. */
volatile u32 t_dbg_op, t_dbg_run, t_dbg_done, t_dbg_last;
volatile u32 t_ld_run, t_ld_n, t_ld_log[64];
volatile u32 t_ldx_calls, t_ldx_vb;   /* sync-read polls, those masked (SR.I 15) */

static void dbg_step(void)
{
    u32 op = t_dbg_op;

    if (!op || S.run != t_dbg_run)
        return;
    if (!REG16(TDD_EXIT_WORD)) {
        REG16(TDD_EXIT_WORD) = 60;
        REG8(TDD_MAIN_STATE) = op == 1;
    } else if (op == 1 && !REG8(TDD_MAIN_STATE)) {
        REG8(TDD_MAIN_STATE) = 1;               /* a request in flight with main state 0 (the STAGE14 boss) */
    }
    t_dbg_last = op | S.run << 8;
    t_dbg_done++;
    t_dbg_op = 0;
}
#endif

/* One lockstep step (the frame hook and the pause loops): this run's pad goes up, this run's bundle comes in, the
 * three players' pads go into the game's block, the lockstep counter ticks. */
static void __attribute__((noinline)) ls_step(void)
{
    u32 sr, chg, have, i;
    u16 row[T3_SEATS];

    sr = ls_mask_irq();
    S.local = t3_up_pad(t_acc, t_local, t_fields - t_step_field, t_together);
    t_acc = 0;
    t_together = 0;
    t_hash = check_word();
    ls_poll();
    ls_offer();
    have = ls_have();
    ls_unmask_irq(sr);
    if (!have) {
        t_in_wait = 1;
        ls_wait();
        t_in_wait = 0;
    }
    sr = ls_mask_irq();
    for (i = 0; i < T3_SEATS; i++)
        row[i] = ls_pad_of(i);
    if (S.run == 0)
        t_present = t3_present(S.seats, 0, row, t_present);
    chg = t3_apply(&tl, row, t_present);
    put_x(chg ? 1u : REG8(TDD_PAD_CHANGED));
    players_auto();
#ifdef DIAG
    dbg_step();
#endif
    S.run++;
    ls_unmask_irq(sr);
    if (t_cnt_owned)
        REG32(TDD_VBLCNT) += TDD_VBL_PER_FRAME;
    t_step_field = t_fields;
}

/* -------------------------------------------------------------- hooks -- */

/* Both FS-init calls in main, SR.I = 15. The first, before LOGO and any load: the mailbox, and online the UART the
 * switchboard left is retired (no interrupts; DTR and RTS stay, so the call stays up). */
u32 tdd_fsinit_c(u32 a0, u32 a1, u32 a2, u32 a3)
{
    static u32 done;

    if (!done) {
        done = 1;
        t_seed = MAILBOX[1];
        t_sseed = MAILBOX[0];
        MAILBOX[0] = MAILBOX[1] = 0;            /* a reset must not find it again */
        t_seats = t3_seats(t_seed);
        if (t_seats) {
            u32 sr = ls_mask_irq();
            uart_wr(LCR, ls_rd(LCR) & 0x7F);
            uart_wr(IER, 0);
            uart_wr(MCR, ls_rd(MCR) & 0xF7);    /* OUT2 off */
            BIOS_SETUINT(UART_VECTOR, 0);
            ls_unmask_irq(sr);
        }
    }
    return g_fsinit(a0, a1, a2, a3);
}

/* The frame sync's only per-frame call (0x0602E886 in 0x0602E830, exe and all 16 overlays). */
void tdd_frame_c(void)
{
    g_sync();
    if (!t_tried) {
        t_tried = 1;
        if (t_seats)
            session_start();
    }
    if (t_active) {
        REG32(TDD_BUSY_POOL) = (u32)&tdd_busy0;   /* cdgate: online the state-3 busy test reads 0 */
        ls_vbl_chain(LS_VEC_VBLANK_OUT);
        ls_step();
    }
}

/* Every load-by-name. Stage and DUKSEGA loads run with SR.I = 15: an old run's STALL first gives the helper its
 * longer quiet allowance (as ls_keepalive's), masked. */
static void load_note(void)
{
    if (t_active && S.run >= 2) {
        u32 sr = ls_mask_irq();
        S.run -= 2;
        ls_send(0, LS_STALL);
        S.run += 2;
        ls_unmask_irq(sr);
    }
}

u32 tdd_load_c(u32 a0, u32 a1, u32 a2, u32 a3)
{
    u32 r;

    load_note();
    t_ld_cur = 0;
    t3_clk_restart(&t_clk);
    r = g_load(a0, a1, a2, a3);
#ifdef DIAG
    t_ld_log[t_ld_n++ % 64] = REG32(TDD_STAGE_INDEX) << 16 | (t_ld_cur & 0xFFFF);
    t_ld_run = S.run;
#endif
    return r;
}

/* The sync read loop's GFS_NwExecOne (0x060377B4, every GFS_Load / GFS_Fread, all with SR.I = 15): online each pass
 * polls the field clock first, so a load keeps the FIFO read and the line alive whatever the drive's speed. */
u32 tdd_ldexec_c(u32 h)
{
#ifdef DIAG
    t_ldx_calls++;
    t_ldx_vb += (get_sr() & 0xF0u) == 0xF0u;
#endif
    if (t_active)
        poll_field();
    return (u32)g_ldexec(h);
}

/* The LOGO.OVL load: after the ending video (return PC 0x06028DAC) the game ends for everyone. */
u32 tdd_logo_load_c(u32 a0, u32 a1, u32 a2, u32 ret_pc)
{
    if (t_active && tl_is_ending_logo_load(ret_pc, TDD_ENDING_PC))
        WHY(2), t_end();
    return tdd_load_c(a0, a1, a2, 0);
}

/* The DUKSEGA load (play_video, id in r7): online an idle-title INTRO is skipped through DUKSEGA's own pre-file Start
 * check, the same on every console. No steps run inside a video; the VBL keeps the line up. */
u32 tdd_duk_load_c(u32 a0, u32 a1, u32 a2, u32 id)
{
    u32 r;

    if (t_active)
        tl_zero_edges(&tl), commit(0);
    r = tdd_load_c(a0, a1, a2, 0);
    if (t_active) {
        t_in_video = 1;
        if (tl_video_skip(1, id)) {
            t_inj = tl_inject_start(&tl);
            commit(0);
        }
    }
    return r;
}

u32 tdd_post_video_c(u32 a0, u32 a1, u32 a2, u32 a3)
{
    if (t_in_video) {
        t_in_video = 0;
        tl_uninject(&tl, t_inj);
        t_inj = 0;
        commit(0);
    }
    return g_postvideo(a0, a1, a2, a3);
}

/* The in-stage pause loops have no frame wait: online each iteration waits for the next field, then steps. */
void tdd_pause_tick_c(void)
{
    g_pausesnd();
    if (tl_pause_action(t_active) == TL_PAUSE_EXCHANGE) {
        while (t_fields == t_step_field)
            poll_field();
        ls_step();
    }
}

/* CONTINUE No, its countdown, or its own A+B+C+Start: the game ends for everyone; Yes is native. */
u32 tdd_continue_c(u32 a0, u32 a1, u32 a2, u32 a3)
{
    u32 r = g_continue(a0, a1, a2, a3);
    if (tl_continue_action(t_active, r) == TL_CONT_QUIT)
        WHY(3), t_end();
    return r;
}

/* The in-game exit request (1, 2) is inert online; a player's A+B+C+Start leaves through LEAD 0x80 (tdd_parse_c). */
u32 tdd_exitreq_c(u32 a0, u32 a1, u32 a2, u32 a3)
{
    if (tl_exitreq_action(t_active, REG8(TDD_DEMO_FLAG), a1) == TL_XR_SUPPRESS)
        return 0;
    return g_exitreq(a0, a1, a2, a3);
}

/* The title's native soft reset (SYS_EXECDMP) does nothing online. */
void tdd_softreset_c(void)
{
    if (tl_softreset_action(t_active) == TL_SR_SUPPRESS)
        return;
    (*(fn0 volatile *)TDD_BIOS_EXECDMP)();
}

/* ------------------------------- cdgate: the async CD read completes on the same step on every console ------- */
const u32 tdd_busy0 = 0;

static tl_s32 cd_exec(tl_u32 h)
{
    return (tl_s32)g_nwexec(h);
}

static void cd_stat(tl_u32 h, tl_s32 *amode, tl_s32 *ndata)
{
    g_nwstat(h, amode, ndata);
}

u32 tdd_nwexec_c(u32 h)
{
    tl_s32 r;
    tl_u32 o, t;

    if (!t_active)
        return (u32)cd_exec(h);
    o = tl_cd_poll(1, h, TDD_NWEXEC_MAX_VBL, cd_exec, cd_stat, (const volatile tl_s32 *)TDD_LOAD_SIZE,
                   (const volatile tl_u32 *)&t_fields, &r, &t);
    if (o == TL_CD_STUCK)
        fatal(0xD6013DD9UL, 1);
    return (u32)r;
}

void tdd_strstop_c(void)
{
    u32 t0 = t_fields;

    if (t_active)
        while (REG32(TDD_STR_BUSY)) {
            g_strserver();
            if (t_fields - t0 > TDD_NWEXEC_MAX_VBL)
                fatal(0xD6013DD9UL, 2);
        }
    g_strstop();
}

/* R1: STAGE9's fade engine steps once per frame request online, every pending VBL offline. r0-r2 and T only; called
 * from VBL-IN 0x0602E910 through pools 0x0602E950 / 0x0602E954. */
__asm__("\t.text\n\t.align 2\n"
        "\t.global _tdd_fchg\n_tdd_fchg:\n"
        "\tmov.l 1f,r1\n\tmov.l @r1,r1\n"                /* t_active */
        "\ttst r1,r1\n\tmovt r2\n"                       /* r2 = offline */
        "\tmov.l 2f,r1\n\tmov.l @r1,r1\n"                /* [0x0604B6E8]: first pending VBL */
        "\tor r2,r1\n\tmov.l 3f,r2\n"
        "\tmov.l 4f,r0\n\tjmp @r0\n"                     /* the frame change; PR = the caller's */
        "\tmov.l r1,@r2\n"                               /* (delay slot) tdd_fstep_ok */
        "\t.global _tdd_fstep\n_tdd_fstep:\n"
        "\tmov.l 3f,r1\n\tmov.l @r1,r1\n"
        "\ttst r1,r1\n\tbt 9f\n"                         /* not a stepping VBL: return */
        "\tmov.l 5f,r0\n\tjmp @r0\n\tnop\n"              /* the fade step; PR = the caller's */
        "9:\trts\n\tnop\n"
        "\t.align 2\n"
        "1:\t.long _t_active\n2:\t.long 0x0604B6E8\n3:\t.long _tdd_fstep_ok\n"
        "4:\t.long 0x06040B38\n5:\t.long 0x0602F4F8\n");

/* ------------------------------------------ backup RAM: the host's record online ---- */
/* LOGO's 5 BUP pool words point at tdd_bup_vec; its Stat, Write and Read go through ls_bup (patches/common/lssave.h):
 * offline the console's own, in a session the host's 3DWARVES_ON on every console, written back by the host only. */
static fn4 bup_real(u32 off)
{
    return *(fn4 *)(REG32(TDD_BUP_VECTOR) + off);
}

#define LS_SAVE_AT   0x060FC000
#define LS_SAVE_MAX  0x10
#define LS_SAVE_ON() (t_seats && LS_SAVE->magic == LS_SAVE_MAGIC && LS_SAVE->len <= LS_SAVE_MAX)
#define LS_SAVE_REAL(op, a, b, c, d) ((long)bup_real(4u * (u32)(op))((u32)(a), (u32)(b), (u32)(c), (u32)(d)))
#include "lssave.h"

u32 tdd_bup_stat_c(u32 a, u32 b, u32 c, u32 d)
{
    return (u32)ls_bup((long)a, (long)b, (long)c, (long)d, LS_B_STAT);
}

u32 tdd_bup_write_c(u32 a, u32 b, u32 c, u32 d)
{
    return (u32)ls_bup((long)a, (long)b, (long)c, (long)d, LS_B_WRITE);
}

/* LOGO(1) decodes the record before the first frame hook (t3_rec_online). */
u32 tdd_bup_read_c(u32 a, u32 b, u32 c, u32 d)
{
    u32 r = (u32)ls_bup((long)a, (long)b, (long)c, (long)d, LS_B_READ);

    if (!r && LS_SAVE_ON())
        t3_rec_online((t3_u8 *)c, LS_SAVE->len);
    return r;
}

/* entries nobody reaches through these pool words */
static u32 bup_other(u32 a, u32 b, u32 c, u32 d)
{
    (void)a; (void)b; (void)c; (void)d;
    fatal(0xD6013DD7UL, 0);
}

TDD_THUNK(tdd_bup_stat, tdd_bup_stat_c);
TDD_THUNK(tdd_bup_write, tdd_bup_write_c);
TDD_THUNK(tdd_bup_read, tdd_bup_read_c);
extern u32 tdd_bup_stat(u32, u32, u32, u32);
extern u32 tdd_bup_write(u32, u32, u32, u32);
extern u32 tdd_bup_read(u32, u32, u32, u32);

static fn4 const tdd_bup_tbl[10] = {
    bup_other, bup_other, bup_other, tdd_bup_stat, tdd_bup_write,
    tdd_bup_read, bup_other, bup_other, bup_other, bup_other,
};
const u32 tdd_bup_vec = (u32)tdd_bup_tbl;

/* ------------------------------ DUKSEGA's allocation guard (the user's fix round 2), offline and online ---- */
/* The video player's malloc (0x06061830, kind in r5) and calloc (0x06061860, kind in r6) wrappers call MEM_Malloc
 * through pool words 0x06061858 / 0x060618A0: a NULL stops this console with a code (t3_alloc_fault) instead of the
 * wrapper's NULL or its fixed LWRAM block 0x00200000. */
static u32 (*volatile const g_malloc)(u32) = (u32 (*)(u32))TDD_MEM_MALLOC;

u32 tdd_duk_malloc_c(u32 size, u32 kind)
{
    u32 r = g_malloc(size), detail = 0, code;

    code = t3_alloc_fault(r, size, kind, &detail);
    if (code)
        fatal(code, detail);
    return r;
}

u32 tdd_duk_calloc_c(u32 size, u32 a1, u32 kind)
{
    u32 r = g_malloc(size), detail = 0, code;

    (void)a1;
    code = t3_alloc_fault(r, size, kind, &detail);
    if (code)
        fatal(code, detail);
    return r;
}

TDD_THUNK(tdd_duk_malloc, tdd_duk_malloc_c);
TDD_THUNK(tdd_duk_calloc, tdd_duk_calloc_c);

/* ------------------------------------------------------------ thunks ---- */
TDD_THUNK(tdd_frame, tdd_frame_c);
TDD_THUNK(tdd_fsinit, tdd_fsinit_c);
TDD_THUNK(tdd_vbl, tdd_vbl_c);
TDD_THUNK(tdd_duk_vbl, tdd_duk_vbl_c);
TDD_THUNK(tdd_parse, tdd_parse_c);
TDD_THUNK(tdd_load, tdd_load_c);
TDD_THUNK(tdd_padreset, tdd_padreset_c);
TDD_THUNK(tdd_softreset, tdd_softreset_c);
TDD_THUNK(tdd_pause_tick, tdd_pause_tick_c);
TDD_THUNK(tdd_continue, tdd_continue_c);
TDD_THUNK(tdd_exitreq, tdd_exitreq_c);
TDD_THUNK(tdd_post_video, tdd_post_video_c);
TDD_THUNK(tdd_ldexec, tdd_ldexec_c);
extern void tdd_softreset(void);
const u32 tdd_softreset_vec = (u32)tdd_softreset;   /* the game reads *vec */
/* tdd_logo_load: like TDD_THUNK, plus r7 = the caller's PR (return address) */
__asm__("\t.text\n\t.align 2\n\t.global _tdd_logo_load\n"
        "_tdd_logo_load:\n"
        "\tsts pr,r7\n\tmov.l 1f,r0\n\tbra _tdd_thunk_common\n\tnop\n"
        "\t.align 2\n1:\t.long _tdd_logo_load_c\n");
/* tdd_duk_load: like TDD_THUNK, plus r7 = play_video's r9 (the video id) */
__asm__("\t.text\n\t.align 2\n\t.global _tdd_duk_load\n"
        "_tdd_duk_load:\n"
        "\tmov r9,r7\n\tmov.l 1f,r0\n\tbra _tdd_thunk_common\n\tnop\n"
        "\t.align 2\n1:\t.long _tdd_duk_load_c\n");
