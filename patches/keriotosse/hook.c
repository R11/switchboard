/* Keriotosse! (Japan) for four Saturns, from the retail disc: the game logic of LikeAGFeld's Keriotosse XBAND port
 * (K10a, with K11's GAME5 fix) with the transport replaced by lockstep (patches/common/lsnet.h), one step per hooked
 * slSynch. Offline (no START seed) it is that port's game played locally. */
#include "keriotosse.h"
#include "ker_patches.h"
#include "ker_cdda.h"
#include "ker_abi.h"
#include "ker4_logic.h"

#define LS_SEATS K4_NP
#define LS_PADW  2
#define LS_TX_MASKED                /* the VBL drains the UART and sends keepalives */
#define LS_KEEPALIVE                /* info 0: an LS_STALL one can open a wait in the helper */
#define LS_DROP_RESETS
#define LS_READ2
#include "lsnet.h"
#include "ls_vbl.h"

/* The switchboard leaves START's seed at 0x060F3BFC and the session seed before it (hook_boot keeps 0x060F3BF0-FF). */
#define MAILBOX     ((volatile u32 *)0x060F3BF8UL)

/* The session's save, left by the switchboard in KERIIP.BIN's zero tail (own: this console is the host, whose save it
   is): the host's online record KERIOTOSSO0 (mkonline.py --save KERIOTOSSO0:06003300:5C). hook_boot takes it. */
struct shared_save {
    unsigned long magic;
    unsigned short len, own;
    unsigned char dir[36];
    unsigned char data[92];
};
#define SAVE ((struct shared_save *)0x06003300)
#define SAVE_MAX   0x5C

/* hook_boot is linked in .text2 (KERIIP.BIN's tail, 0x06003400), the rest at 0x060F6000. */
#define T2 __attribute__((section(".text2"), noinline, used))
extern u32 hook_start[], image_end[];          /* hook.ld _hook_start, _image_end */

#define IER 4
#define LCR 12
#define MCR 16
#define BIOS_SETUINT (*(void (*volatile *)(u32, void *))0x06000300UL)
#define VEC_VBLANK_IN 0x40u
#define UART_VECTOR   0x5Cu     /* the A-bus vector the XBAND hand-off left set */

/* ------------------------------------------------------------ state ---- */

struct ker_perdig ker_rec[KER_NREC];
void *ker_per_ptr;                 /* = ker_rec online (read as *(Smpc_Peripheral)) */
u8 ker_pc1 = 1;                    /* Per_Connect1 as seen by redirected readers */
u8 ker_zero8 = 0;                  /* Per_Connect1 as seen by the kernel blanking fn online */

static u32 k4_seed, k4_sseed;      /* START's seed and the session seed, from the mailbox */
static u32 k4_active;              /* in a lockstep session */
static u32 k4_present_mask;        /* seats with a console: their players are human */
static volatile u32 k4_in_wait;    /* the main context is in ls_wait: the VBL leaves the UART alone */
static volatile u16 k4_acc;        /* every button held in a field since the last step */
static k4_u8 k4_leave;             /* St A C B held in one field: our player leaves */
static u16 ker_prev[4];
static kl_u32 ker_session_tried;
static struct ker_cdda ker_cd;
static u32 ker_cold_pending;
static u32 ker_sel_lock;
volatile u32 ker_sel_loc;
static u32 ker_last_idx = 0xFFu;
static u32 ker_save_magic, ker_save_len, ker_save_own;     /* the shared save, as hook_boot found it */
static u8 ker_save_data[SAVE_MAX];
void (*volatile ker_vbl_orig)(void);
void ker_vbl_isr(void);            /* below */

/* Game routines through volatile pointers: never a constant cast at the call (D24). */
static void (*volatile const g_slsynch)(void) = (void (*)(void))KER_SLSYNCH;
static kl_u32 (*volatile const g_slrandom)(void) = (kl_u32 (*)(void))KER_SLRANDOM;
static void (*volatile const g_early)(void) = (void (*)(void))KER_EARLY_INIT;
static void (*volatile const g_intfunc)(void *) = (void (*)(void *))KER_SLINTFUNC;
static void (*volatile const g_module)(void) = (void (*)(void))KER_MODULE;
static u32 (*volatile const g_slinit)(u32, u32, u32) = (u32 (*)(u32, u32, u32))KER_SLINITSYS;
static void (*volatile const g_bupinit)(void) = (void (*)(void))KER_MENU_BUPINIT;
static u32 (*volatile const g_select)(void) = (u32 (*)(void))KER_VS_SELECT;
static u32 (*volatile const g_cdplay)(u32) = (u32 (*)(u32))KER_CDPLAY;
static u32 (*volatile const g_cdstat)(u32) = (u32 (*)(u32))KER_CDSTAT;
static kl_u32 (*volatile const g_shl)(kl_u32, kl_u32) = (kl_u32 (*)(kl_u32, kl_u32))KER_SHL;
static u32 (*volatile const g_writer)(void) = (u32 (*)(void))KER_MENU_WRITER;

/* ------------------------------------------------------------- boot ---- */

/* The shared save into the hook's bss; the block is cleared so that a later launch without one never finds it. */
static inline __attribute__((always_inline)) void ker_take_save(void)
{
    volatile struct shared_save *b = (volatile struct shared_save *)XB_CT(SAVE);
    u32 i;

    ker_save_magic = b->magic;
    ker_save_len = b->len;
    ker_save_own = b->magic == K4_SAVE_MAGIC && b->own;
    for (i = 0; i < SAVE_MAX; i++)
        ker_save_data[i] = b->data[i];
    b->magic = 0;
}

/* In place of the kernel, by the game's own AIP (its jsr literal IP+0xFB4): the hook image appended to /KERI/0 (at the
 * kernel's end, read cache-through: the CD load wrote it) to 0x060F6000; the RAM K10a's stub left zero zeroed
 * (k4_zero_range); the shared save taken; then the kernel, as the AIP would have entered it. No call before the
 * copy: the code at 0x060F6000 is not there yet. */
void T2 hook_boot(void)
{
    const volatile u32 *s = (const volatile u32 *)XB_CT(KER_IMAGE_SRC);
    volatile u32 *d = (volatile u32 *)hook_start, *p;
    void (*volatile g_kernel)(void) = (void (*)(void))KER_KERNEL;
    u32 i, lo, hi, sp;

    while (d < (volatile u32 *)image_end)
        *d++ = *s++;
    __asm__ volatile("mov r15,%0" : "=r"(sp));
    for (i = 0; k4_zero_range(i, (u32)image_end, sp, &lo, &hi); i++)
        for (p = (volatile u32 *)lo; p < (volatile u32 *)hi; p++)
            *p = 0;
    ker_take_save();
    g_kernel();
}

static u32 get_vbr(void)
{
    u32 v;
    __asm__ volatile("stc vbr,%0" : "=r"(v));
    return v;
}

static void __attribute__((noinline)) ureg(int r, u8 v)
{
    LS_UART[r] = v;
    LS_QUIRK = 0;
}

/* The aux hash: the lockstep RNG, read at the step's packet (nothing draws it between the step and the send). */
static unsigned long ls_hash(void)
{
    u32 v = *(volatile u32 *)KER_RNG;

    v ^= v >> 16;
    v ^= v >> 8;
    return v;
}

/* This console's pad: the first valid SGL record, active high. */
static u16 local_pad(void)
{
    const volatile struct ker_perdig *r = *(const volatile struct ker_perdig *const volatile *)KER_SMPC_PP;
    u32 i;

    if (!r)
        return 0;
    for (i = 0; i < KER_NREC; i++)
        if (k4_valid_id(r[i].id))
            return (u16)(~r[i].data & K4_BUTTONS);
    return 0;
}

/* -------------------------------------------------------------- VBL ---- */

/* Every field, before the game's own V-Blank-IN handler. lsnet runs here or in the main context with interrupts masked,
   except ls_wait, during which this does no UART work. */
u32 ker_vbl_core(void)
{
    if (!k4_active)
        return 0;
    k4_acc = (u16)k4_field(&k4_leave, k4_acc, local_pad());
    if (k4_in_wait)
        return 0;
    ls_rx();                        /* the 16-byte FIFO, once a field (the helper's pacing assumes it) */
    ls_keepalive();
    return 0;
}

/* V-Blank-OUT, before the game's: the field's second read. */
void ls_vbl_core(void)
{
    if (k4_active && !k4_in_wait)
        ls_vbl_read2();
}

/* VECTOR-mode V-Blank-IN ISR: the saved registers sit under two reserved words that become a [handler][SR] frame, so
 * RTE enters the game's own handler with its [PC][SR] frame intact. */
__asm__(".text\n"
        ".align 2\n"
        ".global _ker_vbl_isr\n"
        "_ker_vbl_isr:\n"
        "  add #-8,r15\n"
        "  mov.l r0,@-r15\n  mov.l r1,@-r15\n  mov.l r2,@-r15\n  mov.l r3,@-r15\n"
        "  mov.l r4,@-r15\n  mov.l r5,@-r15\n  mov.l r6,@-r15\n  mov.l r7,@-r15\n"
        "  sts.l pr,@-r15\n  sts.l mach,@-r15\n  sts.l macl,@-r15\n"
        "  mov.l 1f,r0\n"
        "  jsr @r0\n"
        "  nop\n"
        "  lds.l @r15+,macl\n  lds.l @r15+,mach\n  lds.l @r15+,pr\n"
        "  mov.l @r15+,r7\n  mov.l @r15+,r6\n  mov.l @r15+,r5\n  mov.l @r15+,r4\n"
        "  mov.l @r15+,r3\n  mov.l @r15+,r2\n"
        "  mov.l 2f,r0\n"
        "  mov.l @r0,r0\n"
        "  tst r0,r0\n"
        "  bt 3f\n"
        "  mov.l r0,@(8,r15)\n"
        "  stc sr,r0\n"
        "  mov.l r0,@(12,r15)\n"
        "  mov.l @r15+,r1\n"
        "  mov.l @r15+,r0\n"
        "  rte\n"
        "  nop\n"
        "3:\n"
        "  mov.l @r15+,r1\n"
        "  mov.l @r15+,r0\n"
        "  add #8,r15\n"
        "  rte\n"
        "  nop\n"
        "  .align 2\n"
        "1: .long _ker_vbl_core\n"
        "2: .long _ker_vbl_orig\n");

/* Chain in front of whatever V-Blank-IN handler is set (SGL's; slInitSystem and module loads set it again). */
static void vbl_install(void)
{
    u32 sr = ls_mask_irq(), slot = get_vbr() + (VEC_VBLANK_IN << 2);
    u32 cur = *(volatile u32 *)XB_CT(slot);

    if (cur != (u32)ker_vbl_isr) {
        ker_vbl_orig = (void (*)(void))cur;
        *(volatile u32 *)slot = (u32)ker_vbl_isr;
        *(volatile u32 *)XB_CT(slot) = (u32)ker_vbl_isr;
    }
    ls_unmask_irq(sr);
    ls_vbl_chain(LS_VEC_VBLANK_OUT);
}

/* ------------------------------------------------------- patch engine -- */

static kl_u32 prd(kl_u32 a, kl_u32 w)
{
    return w == 2 ? (kl_u32)*(volatile u16 *)XB_CT(a) : (kl_u32)*(volatile u32 *)XB_CT(a);
}

static void pwr(kl_u32 a, kl_u32 w, kl_u32 v)
{
    if (w == 2)
        *(volatile u16 *)a = (u16)v;
    else
        *(volatile u32 *)a = v;
}

volatile u32 ker_fatal_code, ker_fatal_detail;

/* A module that is not the expected file: stop here (every console runs the same disc, so all stop alike); the
 * helper sees the silence and plays the seat as an idle pad. */
static void __attribute__((noreturn)) fatal(u32 code, u32 detail)
{
    ker_fatal_code = code;
    ker_fatal_detail = detail;
    ls_mask_irq();
    for (;;)
        ;
}

static void ker_apply(const struct ker_patch *t, u32 n)
{
    kl_u32 bad = ker_apply_core(t, n, prd, pwr);
    if (bad)
        fatal(0xD6014B01UL, bad);
}

#define APPLY(t) ker_apply((t), KER_N(t))

/* --------------------------------------------------------------- pads -- */

static void ker_pad_write(u32 player, u32 buttons, u32 present)
{
    if (player >= 4)
        return;
    if (ker_sel_lock)              /* the VS select's timer ran out: same step on every console */
        buttons = 0;
    ker_rec[player].id = present ? KER_PER_ID_STNPAD : KER_PER_ID_NONE;
    ker_pad_encode(&ker_rec[player], &ker_prev[player], present ? buttons : 0);
}

static void ker_bind_players(void)
{
    u32 i;
    for (i = 0; i < 4; i++)
        ((struct ker_perdig *volatile *)KER_PTRTBL)[i] = k4_present_mask & (1u << i) ? &ker_rec[i] : 0;
}

static void ker_recs_init(void)
{
    u32 i;
    for (i = 0; i < KER_NREC; i++) {
        ker_rec[i].id = (u8)(i < 4 && (k4_present_mask & (1u << i)) ? KER_PER_ID_STNPAD : KER_PER_ID_NONE);
        ker_rec[i].ext = 0;
        ker_rec[i].data = ker_rec[i].push = ker_rec[i].pull = 0xFFFF;
    }
    for (i = 0; i < 4; i++)
        ker_prev[i] = 0;
    ker_per_ptr = ker_rec;
    ker_bind_players();
}

/* ------------------------------------------------------------ session -- */

/* At the first LOGO or MENU dispatch (after CHEK): what each console's own boot left (RNG, the save, CHEK's
 * backup-RAM result) is set alike here. */
static void ker_session_start(void)
{
    u32 sr;

    if (!k4_seats(k4_seed))         /* 1-4 seats of this disc's wire */
        return;
    ls_take_seed(k4_seed);
    k4_present_mask = (1u << S.seats) - 1;
    APPLY(ker_kernel_online);
    ker_recs_init();
    *(volatile u32 *)KER_RNG = k4_sseed ? k4_sseed : 1;       /* the helper's session seed, the same on every seat */
    *(volatile u8 *)KER_FLAGS |= KER_FLAG_NOSAVE;            /* CHEK set 0x80 and cleared 0x40 on every console */
    sr = ls_mask_irq();
    ls_arm();
    ls_unmask_irq(sr);
    k4_active = 1;
    vbl_install();
}

/* The post-match Main Menu / pause Quit, at the same run on every console: back to the switchboard. */
static void __attribute__((noreturn)) ker_end(void)
{
    ls_sysres();
}

/* One lockstep step, after the game's slSynch: this run's pad up, its bundle in, the four players' records from it. */
static void ker_step(void)
{
    u32 sr, i;
    const ls_pad *row;

    sr = ls_mask_irq();
    S.local = (ls_pad)k4_step_pad(&k4_leave, k4_acc, local_pad());
    k4_acc = 0;
    ls_poll();
    ls_offer();
    if (!ls_have()) {
        k4_in_wait = 1;
        ls_unmask_irq(sr);
        ls_wait();                  /* the game's VBL runs meanwhile; a lost call resets (LS_DROP_RESETS) */
        sr = ls_mask_irq();
        k4_in_wait = 0;
    }
    row = S.q[S.run % LS_QN];
    if (S.run == 0) {
        k4_present_mask = k4_present(S.seats, 0, row, k4_present_mask);
        ker_bind_players();
    }
    for (i = 0; i < 4; i++)
        ker_pad_write(i, k4_buttons(row, k4_present_mask, i), (k4_present_mask >> i) & 1);
    S.run++;
    ls_unmask_irq(sr);
}

/* -------------------------------------------------------------- hooks -- */

void ker_early_init(void)
{
    KER_MAC_SAVE;
    k4_seed = MAILBOX[1];
    k4_sseed = MAILBOX[0];
    MAILBOX[0] = MAILBOX[1] = 0;                /* a reset must not find it again */
    if (k4_seats(k4_seed)) {                    /* the UART the switchboard left: no interrupts */
        u32 sr = ls_mask_irq();
        ureg(LCR, ls_rd(LCR) & 0x7F);
        ureg(IER, 0);
        ureg(MCR, ls_rd(MCR) & 0xF7);           /* OUT2 off; DTR and RTS stay: the call stays up */
        BIOS_SETUINT(UART_VECTOR, 0);
        ls_unmask_irq(sr);
    }
    g_early();
    KER_MAC_RESTORE;
}

void ker_main_top(void *fn)
{
    u32 idx, nidx;
    KER_MAC_SAVE;
    g_intfunc(fn);
    if (k4_active) {
        idx = *(volatile u8 *)KER_MODIDX;
        if (ker_quit_on(ker_last_idx, idx))
            ker_end();
        nidx = ker_remap(idx);
        if (nidx != idx)
            *(volatile u8 *)KER_MODIDX = (u8)nidx;
    }
    KER_MAC_RESTORE;
}

static void ker_apply_online(kl_u32 idx)
{
    static const struct ker_patch *const games[9] = {
        ker_game1_online, ker_game2_online, ker_game3_online, ker_game4_online,
        ker_game5_online, ker_game6_online, ker_game7_online, ker_game8_online,
        ker_game9_online,
    };
    static const u8 ngames[9] = {
        KER_N(ker_game1_online), KER_N(ker_game2_online), KER_N(ker_game3_online),
        KER_N(ker_game4_online), KER_N(ker_game5_online), KER_N(ker_game6_online),
        KER_N(ker_game7_online), KER_N(ker_game8_online), KER_N(ker_game9_online),
    };
    kl_u32 k = ker_online_kind(idx);
    if (k == 1)
        APPLY(ker_menu_online);
    else if (k == 2)
        APPLY(ker_story_online);
    else if (k >= 10)
        ker_apply(games[k - 10], ngames[k - 10]);
    else
        fatal(0xD6014B02UL, idx);
}

static kl_u32 ker_active(void) { return k4_active; }
static void ker_menu_always_apply(void) { APPLY(ker_menu_always); }
static void ker_call_module(void) { g_module(); }

static void ker_logo_exit(void)
{
    *(volatile u8 *)KER_FLAGS = ker_logo_flags(*(volatile u8 *)KER_FLAGS);
    APPLY(ker_cold_vs);
    ker_cold_pending = 1;
    *(volatile u8 *)KER_MODIDX = (u8)KER_LOGO_NEXT;
}

static const struct ker_dispatch_ops ker_ops = {
    &ker_session_tried, ker_session_start, ker_active, ker_menu_always_apply,
    ker_apply_online, vbl_install, ker_call_module, ker_logo_exit,
};

void ker_dispatch(void)
{
    u32 idx = *(volatile u8 *)KER_MODIDX;
    KER_MAC_SAVE;
    if (idx == 1)
        APPLY(ker_chek_splash_skip);
    if (ker_cold_pending && idx == KER_LOGO_NEXT) {
        APPLY(ker_cold_vs_restore);
        ker_cold_pending = 0;
    }
    ker_last_idx = idx;
    ker_dispatch_core(idx, &ker_ops);
    KER_MAC_RESTORE;
}

void ker_synch(void)
{
    KER_MAC_SAVE;
    g_slsynch();
    if (k4_active) {
        (void)g_slrandom();                     /* the draw ker_kernel_online moved out of _slSynch (H5) */
        ker_step();
        ker_cdda_frame(&ker_cd, *(volatile u8 *)KER_SGL_VPF);
    }
    KER_MAC_RESTORE;
}

static __attribute__((noinline)) kl_u32 ker_rand(void)
{
    return g_slrandom();
}

static __attribute__((noinline)) kl_u32 ker_shl(kl_u32 v, kl_u32 n)
{
    return g_shl(v, n);
}

void ker_sel_frame(kl_u32 *loc)
{
    u32 p;
    ker_sel_loc = (u32)loc;
    if (!k4_active)
        return;
    for (p = 0; p < 4; p++)                     /* every human is in the select */
        if ((k4_present_mask & (1u << p)) && loc[p] == 3)
            loc[p] = 4;
    if (ker_sel_expire(loc, (volatile kl_u8 *)KER_SEL_CHARS, ker_rand, ker_shl))
        ker_sel_lock = 1;
}

u32 ker_select_wrap(void)
{
    u32 r;
    KER_MAC_SAVE;
    ker_sel_lock = 0;
    if (k4_active)
        ker_bind_players();                     /* MENU's init may have rebuilt the table */
    r = g_select();
    ker_sel_lock = 0;
    KER_MAC_RESTORE;
    return r;
}

u32 ker_slinit_wrap(u32 a0, u32 a1, u32 a2)
{
    u32 r;
    KER_MAC_SAVE;
    r = g_slinit(a0, a1, a2);
    if (k4_active)
        vbl_install();
    KER_MAC_RESTORE;
    return r;
}

/* Online, at each MENU entry: every console plays the host's online record (the shared save, when MENU's loader would
 * take it), else MENU's defaults. Only the host's console runs MENU's BUP init (BUP_Init, for its writes; the record
 * it loads is replaced here); flag 0x20 keeps the game's own writers off on every console. */
void ker_menu_bup_wrap(void)
{
    const volatile u8 *src;
    u32 i;
    KER_MAC_SAVE;
    if (!k4_active) {
        g_bupinit();
        KER_MAC_RESTORE;
        return;
    }
    if (ker_save_own)
        g_bupinit();
    src = k4_save_ok(ker_save_magic, ker_save_len, ker_save_data) ? (const volatile u8 *)ker_save_data
                                                                   : (const volatile u8 *)KER_SAVE_DEFAULTS;
    for (i = 0; i < KER_SAVE_LEN; i++)
        ((volatile u8 *)KER_SAVE_REC)[i] = src[i];
    *(volatile u8 *)KER_FLAGS |= KER_FLAG_NOSAVE;
    KER_MAC_RESTORE;
}

/* MENU's record writer 0x06021924 (its three callers): online every console goes on as the game does with flag 0x20
 * (0, nothing written); the host's console also writes the session's record to its online save KERIOTOSSO0 (the name
 * ker_menu_online sets), keeping the checksum byte the writer stores, so every console's record stays alike. Its
 * failure dialog is a no-op online (ker_menu_online). */
u32 ker_menu_save_wrap(void)
{
    u32 r;
    u8 sum;
    KER_MAC_SAVE;
    r = 0;
    if (!k4_active)
        r = g_writer();
    else if (ker_save_own) {
        sum = *(volatile u8 *)(KER_SAVE_REC + K4_SAVE_SUM);
        *(volatile u8 *)KER_FLAGS &= ~KER_FLAG_NOSAVE;
        (void)g_writer();
        *(volatile u8 *)KER_FLAGS |= KER_FLAG_NOSAVE;
        *(volatile u8 *)(KER_SAVE_REC + K4_SAVE_SUM) = sum;
    }
    KER_MAC_RESTORE;
    return r;
}

void ker_bup_msg_noop(u32 kind)
{
    (void)kind;
}

u32 ker_cdplay_wrap(u32 ply)
{
    u32 r;
    KER_MAC_SAVE;
    ker_cdda_play(&ker_cd, (const kl_u8 *)ply, ker_cdda_vbls, KER_CDDA_NTRACKS);
    r = g_cdplay(ply);
    KER_MAC_RESTORE;
    return r;
}

u32 ker_cdstat_wrap(u32 buf)
{
    KER_MAC_SAVE;
    (void)g_cdstat(buf);
    *(volatile u8 *)buf = (u8)ker_cdda_state(&ker_cd);
    KER_MAC_RESTORE;
    return 0;
}

/* ker_patches.h's ker_boot (K10a's load barrier trampoline) is not applied: lockstep needs no load barrier. */
u32 ker_load_wrap(u32 a0, u32 a1, u32 a2, u32 a3)
{
    return ker_load_orig(a0, a1, a2, a3);
}
