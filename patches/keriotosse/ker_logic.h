/* ker_logic.h: the K10a port's game logic, no addresses or libc (`unsigned int` is 32 bits on SH-2 GCC and the host). */
#ifndef KER_LOGIC_H
#define KER_LOGIC_H

typedef unsigned int   kl_u32;
typedef unsigned short kl_u16;
typedef unsigned char  kl_u8;

/* runtime patch table entry (ker_patches.h) */
struct ker_patch {
    kl_u32 addr;
    kl_u32 orig;
    kl_u32 val;
    kl_u32 width;              /* 2 or 4 */
};

/* SGL PerDigital (SL_DEF.H l.1404-1411): 24 B */
struct ker_perdig {
    kl_u8  id, ext;
    kl_u16 data, push, pull;   /* active-low */
    kl_u32 dummy2[4];
};


typedef kl_u32 (*ker_rd_fn)(kl_u32 addr, kl_u32 width);
typedef void   (*ker_wr_fn)(kl_u32 addr, kl_u32 width, kl_u32 val);

/* Every entry must read orig or val, else nothing is written and the first bad address is returned; then every entry is
 * written, already patched or not, so a stale cached read cannot skip one. */
static inline kl_u32 ker_apply_core(const struct ker_patch *t, kl_u32 n,
                                    ker_rd_fn rd, ker_wr_fn wr)
{
    kl_u32 i, cur;
    for (i = 0; i < n; i++) {
        cur = rd(t[i].addr, t[i].width);
        if (cur != t[i].orig && cur != t[i].val)
            return t[i].addr;
    }
    for (i = 0; i < n; i++)
        wr(t[i].addr, t[i].width, t[i].val);
    return 0;
}

/* A player's buttons (active high) -> the SGL record: data held, push newly pressed, pull newly released, active low. */
static inline void ker_pad_encode(struct ker_perdig *r, kl_u16 *prev, kl_u32 buttons)
{
    kl_u32 now = buttons & 0xFFFFu, was = *prev;
    r->data = (kl_u16)~now;
    r->push = (kl_u16)~(now & ~was);
    r->pull = (kl_u16)~(was & ~now);
    *prev = (kl_u16)now;
}

/* Online module-index remap (H11): LOGO 0 / CHEK 1 / DEMO 2 / RECD 9 /
 * STFF 10 -> 3 (LOGO's own successor); everything else unchanged. */
static inline kl_u32 ker_remap(kl_u32 idx)
{
    if (idx <= 2 || idx == 9 || idx == 10)
        return 3;
    return idx;
}

/* Which online table a module index uses: 1 MENU (3..7), 2 STORY (8),
 * 10+n GAME(n+1) (11..19), 0 none (online = halt). */
static inline kl_u32 ker_online_kind(kl_u32 idx)
{
    if (idx >= 3 && idx <= 7)
        return 1;
    if (idx == 8)
        return 2;
    if (idx >= 11 && idx <= 19)
        return 10 + (idx - 11);
    return 0;
}

/* Online LOGO (index 0, the intro movie, whose skip reads the raw pad) is not run: its two exit writes are made instead,
 * *0x06018C01 = its successor and *0x06018C00 &= 0xE7 (LOGO 0x0601D0B8, 0x0601D00C). */
#define KER_IDX_LOGO      0u
#define KER_LOGO_NATIVE   3u      /* LOGO 0x0601D0BA mov #3 (the title) */
#define KER_LOGO_FLAGMASK 0xE7u   /* LOGO 0x0601D00C and #0xE7 */

/* Online boot goes to MENU index 6, the game's own "back to the VS select"; list 6 lacks MENU.SPR on a cold boot, so the
 * first entry loads list 5 (ker_cold_vs) and the pointer is restored at that dispatch. */
#define KER_LOGO_NEXT     6u      /* online successor: the VS select */
#define KER_IDX_MAINMENU  5u      /* GAME exit kind 1 -> 5 (sign menu) */

static inline kl_u32 ker_is_game(kl_u32 idx)
{
    return idx >= 11 && idx <= 19;
}

/* A GAME module returning to index 5 is the post-match Main Menu or the pause Quit (from the bundles' pads): every
 * console quits at the same main-loop top. Every other exit stays native. */
static inline kl_u32 ker_quit_on(kl_u32 prev_idx, kl_u32 next_idx)
{
    return ker_is_game(prev_idx) && next_idx == KER_IDX_MAINMENU;
}

static inline kl_u8 ker_logo_flags(kl_u8 flags)
{
    return (kl_u8)(flags & KER_LOGO_FLAGMASK);
}

struct ker_dispatch_ops {
    kl_u32 *session_tried;
    void   (*session_start)(void);
    kl_u32 (*active)(void);
    void   (*apply_menu_always)(void);
    void   (*apply_online)(kl_u32 idx);   /* halts when kind == 0 */
    void   (*vbl_reinstall)(void);
    void   (*call_module)(void);
    void   (*logo_exit)(void);            /* LOGO's own exit writes, no movie */
};

/* Dispatch order: session start (first LOGO or MENU dispatch) -> AR unlock
 * (MENU, always) -> online: LOGO's exit instead of LOGO, else the online
 * table + VBL re-install -> the module. Offline nothing else changes. */
static inline void ker_dispatch_core(kl_u32 idx, const struct ker_dispatch_ops *o)
{
    kl_u32 menu = ker_online_kind(idx) == 1;
    if (!*o->session_tried && (menu || idx == KER_IDX_LOGO)) {
        *o->session_tried = 1;
        o->session_start();
    }
    if (menu)
        o->apply_menu_always();
    if (o->active()) {
        if (idx == KER_IDX_LOGO) {
            o->logo_exit();
            return;
        }
        o->apply_online(idx);
        o->vbl_reinstall();
    }
    o->call_module();
}

/* A track's end (CD status PAUSE) is per-console CD timing: online each play arms a countdown of the track's VBLs
 * (ker_cdda.h), each step takes off its VBLs (SGL GBR+0x12), and the status says PAUSE at 0, at one step on all. */
#define KER_CDC_ST_PAUSE 1u
#define KER_CDC_ST_PLAY  3u   /* SEGA_CDC.H l.131 */
#define KER_PTYPE_TNO    2u   /* CDC_PTYPE_TNO, SEGA_CDC.H l.151 */

struct ker_cdda {
    kl_u32 armed;             /* 1 = a finite play is running */
    kl_u32 left;              /* VBLs until PAUSE */
};

static inline kl_u32 ker_be32(const kl_u8 *p)
{
    return ((kl_u32)p[0] << 24) | ((kl_u32)p[1] << 16) | ((kl_u32)p[2] << 8) | p[3];
}

/* ply: CdcPly (start ptype @0, tno @4, end ptype @8, tno @12, pmode @16; repeats pmode & 0x7F, 15 or more endless).
 * A play not by track number, or of a non-audio track, never ends. */
static inline void ker_cdda_play(struct ker_cdda *c, const kl_u8 *ply,
                                 const kl_u16 *tbl, kl_u32 ntracks)
{
    kl_u32 s = ply[4], e = ply[12], rep = ply[16] & 0x7Fu, t, one = 0, total = 0, i;
    c->armed = 0;
    c->left = 0;
    if (ker_be32(ply) != KER_PTYPE_TNO || ker_be32(ply + 8) != KER_PTYPE_TNO)
        return;
    if (rep >= 15u || s == 0 || e < s || e >= ntracks)
        return;
    for (t = s; t <= e; t++) {
        if (tbl[t] == 0)
            return;
        one += tbl[t];
    }
    for (i = 0; i <= rep; i++)
        total += one;
    c->armed = 1;
    c->left = total;
}

static inline void ker_cdda_frame(struct ker_cdda *c, kl_u32 vbl_per_frame)
{
    if (vbl_per_frame == 0)
        vbl_per_frame = 1;
    if (c->armed && c->left)
        c->left = c->left > vbl_per_frame ? c->left - vbl_per_frame : 0;
}

static inline kl_u32 ker_cdda_state(const struct ker_cdda *c)
{
    return (c->armed && c->left == 0) ? KER_CDC_ST_PAUSE : KER_CDC_ST_PLAY;
}

/* The VS select's locals (MENU 0x060202C4, at its r14): per-player state +0..+12 (3 not joined, 4/5 choosing, 6 load
 * model, 7/8 picked), +16 taken mask, +20 players choosing, +28 timer (one per step), +32 characters. */
#define KSL_TAKEN   4
#define KSL_CHOOSE  5
#define KSL_TIMER   7
#define KSL_NCHARS  8
#define KER_SEL_TIMER 1800u       /* 60 s x 30 select frames/s (MENU runs 2 VBL/frame) */

typedef kl_u32 (*ker_rand_fn)(void);           /* slRandom 0x06012270 (lockstep RNG) */
typedef kl_u32 (*ker_shl_fn)(kl_u32 v, kl_u32 n);  /* kernel 0x0600BB88: v << n */

/* Each select frame: 1 once the timer is 0 (the select then gets no pad input); every joined player not yet picked gets
 * a free character from the lockstep RNG and state 6; the game CPU-fills slots still at 3. */
static inline kl_u32 ker_sel_expire(kl_u32 *loc, volatile kl_u8 *chars,
                                    ker_rand_fn rnd, ker_shl_fn shl)
{
    kl_u32 p, n, tries, c, taken;
    if (loc[KSL_TIMER] != 0)
        return 0;
    n = loc[KSL_NCHARS];
    if (n == 0 || n > 31)
        return 1;
    for (p = 0; p < 4; p++) {
        if (loc[p] != 4 && loc[p] != 5)
            continue;
        taken = loc[KSL_TAKEN] & ~shl(1, chars[p]);   /* release its own hover */
        c = 0;
        for (tries = 0; tries < 64; tries++) {
            c = ((rnd() & 0xFFFFu) * n) >> 16;        /* 0..n-1, no divide */
            if (!(taken & shl(1, c)))
                break;
        }
        if (taken & shl(1, c))                        /* bounded: first free */
            for (c = 0; c < n && (taken & shl(1, c)); c++)
                ;
        chars[p] = (kl_u8)c;
        loc[KSL_TAKEN] = taken | shl(1, c);
        if (loc[p] == 4)
            loc[KSL_CHOOSE] += 1;                     /* case 6 decrements it */
        loc[p] = 6;
    }
    return 1;
}

#endif
