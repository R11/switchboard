/* Three Dirty Dwarves' pad block and rules as pure logic, from the XBAND build val12's port (xbandpatcher
 * glue/ports/three_dirty_dwarves, BSD-3-Clause), trimmed to what this hook calls. Pad word: 1 = pressed, b0 Down b1 Up
 * b2 Left b3 Right b4 B b5 A b6 C b7 Start b8-b12 Z Y X R L; the parser 0x0602EC14 fills slots in discovery order. */
#ifndef TDD_LOGIC_H
#define TDD_LOGIC_H

typedef unsigned int   tl_u32;
typedef unsigned short tl_u16;
typedef unsigned char  tl_u8;

#define TL_NPADS        3u
#define TL_BUTTONS      0x1FFFu

/* the game's pad block */
struct tl_block {
    tl_u16 held[TL_NPADS];
    tl_u16 edge[TL_NPADS];
    tl_u8  src[TL_NPADS];
    tl_u8  count, any, chg;
};

/* exchanged per-player state (players, not slots) */
struct tl_state {
    struct tl_block x;          /* authoritative compacted block */
    tl_u16 btn[TL_NPADS];       /* per player, last exchanged held word */
    tl_u16 edge[TL_NPADS];      /* per player, last derived new presses */
    tl_u8  present[TL_NPADS];
    tl_u8  last_count;
};

/* src per player: stable and distinct (the input step compares src[i] with the value latched at join, 0x06051F48). */
static const tl_u8 tl_src_const[TL_NPADS] = { 0x01, 0x11, 0x12 };

static inline void tl_reset(struct tl_state *s)
{
    tl_u32 i;
    for (i = 0; i < TL_NPADS; i++) {
        s->x.held[i] = 0; s->x.edge[i] = 0; s->x.src[i] = 0;
        s->btn[i] = 0; s->edge[i] = 0; s->present[i] = 0;
    }
    s->x.count = 0; s->x.any = 0; s->x.chg = 0;
    s->last_count = 0;
}

/* One player's write: edge = held & ~that player's previous held (alike on every console), then the block is
 * compacted as the native parser does. Returns 1 when count changed (the caller raises the sticky flag). */
static inline tl_u32 tl_pad_write(struct tl_state *s, tl_u32 player,
                                  tl_u32 buttons, tl_u32 present)
{
    tl_u32 p, slot, b;
    if (player >= TL_NPADS)
        return 0;
    b = present ? (buttons & TL_BUTTONS) : 0;
    s->edge[player] = (tl_u16)(b & ~(tl_u32)s->btn[player]);
    s->btn[player] = (tl_u16)b;
    s->present[player] = (tl_u8)(present != 0);
    slot = 0;
    for (p = 0; p < TL_NPADS; p++) {
        if (!s->present[p])
            continue;
        s->x.held[slot] = s->btn[p];
        s->x.edge[slot] = s->edge[p];
        s->x.src[slot] = tl_src_const[p];
        slot++;
    }
    s->x.count = (tl_u8)slot;
    s->x.any = (tl_u8)(slot != 0);
    for (; slot < TL_NPADS; slot++) {
        s->x.held[slot] = 0; s->x.edge[slot] = 0; s->x.src[slot] = 0;
    }
    if (s->x.count != s->last_count) {
        s->last_count = s->x.count;
        return 1;
    }
    return 0;
}

/* Clear every new press (before a video: native edges last one INTBACK). */
static inline void tl_zero_edges(struct tl_state *s)
{
    tl_u32 i;
    for (i = 0; i < TL_NPADS; i++) {
        s->x.edge[i] = 0;
        s->edge[i] = 0;
    }
}

/* This console's pads from the block its parser just wrote: the first slot whose src high nibble is 0 is Saturn
 * port 1, 1 is port 2. */
static inline void tl_capture(const struct tl_block *parsed,
                              tl_u32 out_present[2], tl_u32 out_btn[2])
{
    tl_u32 i, n = parsed->count;
    out_present[0] = out_present[1] = 0;
    out_btn[0] = out_btn[1] = 0;
    if (n > TL_NPADS)
        n = TL_NPADS;
    for (i = 0; i < n; i++) {
        tl_u32 port = (tl_u32)parsed->src[i] >> 4;
        if (port < 2 && !out_present[port]) {
            out_present[port] = 1;
            out_btn[port] = parsed->held[i] & TL_BUTTONS;
        }
    }
}

/* After the game's pad-block reset 0x0602E9B0: the changed flag the native parser would raise (count 0 -> n). */
static inline tl_u8 tl_reset_chg(const struct tl_state *s)
{
    return (tl_u8)(s->x.count != 0);
}

/* PLAYERS 0x06051BB0 online outside the attract demo: the exchanged pad count, 1 to 3; 0 = do not write. */
static inline tl_u32 tl_players_value(tl_u32 online, tl_u32 demo, tl_u32 count)
{
    if (!online || demo)
        return 0u;
    if (count == 0u)
        return 1u;
    return count > TL_NPADS ? TL_NPADS : count;
}

/* play_video's id (0, 1 and > 5: INTRO.AVI): online the INTRO is skipped on every console by Start ORed into slot 0's
 * held word, so DUKSEGA's own pre-file check 0x06060076 takes its skip branch; tl_uninject clears exactly those bits. */
#define TL_START 0x0080u
static inline tl_u32 tl_video_skip(tl_u32 online, tl_u32 id)
{
    return online && (id <= 1u || id > 5u);
}
static inline tl_u32 tl_inject_start(struct tl_state *s)
{
    tl_u32 m = TL_START & ~(tl_u32)s->x.held[0];
    s->x.held[0] = (tl_u16)(s->x.held[0] | TL_START);
    return m;
}
static inline void tl_uninject(struct tl_state *s, tl_u32 m)
{
    s->x.held[0] = (tl_u16)(s->x.held[0] & ~m);
}

/* LOGO.OVL's load from 0x06028DA8 (after the ending video only; the caller passes its return address). */
static inline tl_u32 tl_is_ending_logo_load(tl_u32 return_pc, tl_u32 ending_pc)
{
    return return_pc == ending_pc;
}

/* The title's soft reset (A+B+C held, Start pressed: SYS_EXECDMP via *0x0600026C) does nothing online. */
#define TL_SR_NATIVE   1u
#define TL_SR_SUPPRESS 2u
static inline tl_u32 tl_softreset_action(tl_u32 online)
{
    return online ? TL_SR_SUPPRESS : TL_SR_NATIVE;
}

/* CONTINUE 0x0602AD80 returns 1 for YES, 0 for NO, the countdown or A+B+C+Start: online any return <= 0 ends the game. */
#define TL_CONT_NATIVE 1u
#define TL_CONT_QUIT   2u
static inline tl_u32 tl_continue_action(tl_u32 online, tl_u32 ret)
{
    return (online && (int)(short)ret <= 0) ? TL_CONT_QUIT : TL_CONT_NATIVE;
}

/* The input step's exit request 0x0602A4FC(1, 2) (A+B+C held + Start in a game) is inert online; the attract demo's
 * and (1, 4) stay native. */
#define TL_XR_NATIVE   1u
#define TL_XR_SUPPRESS 2u
static inline tl_u32 tl_exitreq_action(tl_u32 online, tl_u32 demo, tl_u32 state)
{
    return (online && !demo && (state & 0xFFu) == 2u) ? TL_XR_SUPPRESS : TL_XR_NATIVE;
}

/* The pause loops (0x0602A360) have no frame wait: online each iteration is one lockstep step. */
#define TL_PAUSE_NATIVE   1u
#define TL_PAUSE_EXCHANGE 2u
static inline tl_u32 tl_pause_action(tl_u32 online)
{
    return online ? TL_PAUSE_EXCHANGE : TL_PAUSE_NATIVE;
}

/* The async CD poll (class 0x17 state 4, STAGE14 0x060630FA) completes inside the step online: ExecOne 0 done, < 0
 * native retry, > 0 done iff GetStat says FREAD (1) with ndata >= the size; STUCK after max_vbl. Offline: one call. */
typedef int tl_s32;
#define TL_CD_DONE   0u
#define TL_CD_NEG    1u
#define TL_CD_STUCK  2u
#define TL_CD_NATIVE 3u
static inline tl_u32 tl_cd_poll(tl_u32 online, tl_u32 h, tl_u32 max_vbl,
                                tl_s32 (*exec)(tl_u32),
                                void (*stat)(tl_u32, tl_s32 *, tl_s32 *),
                                const volatile tl_s32 *size,
                                const volatile tl_u32 *vbl,
                                tl_s32 *r, tl_u32 *spent)
{
    tl_s32 st[2];
    tl_u32 t0 = *vbl, o;
    *spent = 0;
    if (!online) {
        *r = exec(h);
        return TL_CD_NATIVE;
    }
    for (;;) {
        *r = exec(h);
        if (*r == 0) { o = TL_CD_DONE; break; }
        if (*r < 0)  { o = TL_CD_NEG; break; }
        stat(h, &st[0], &st[1]);
        if (st[0] == 1 && st[1] >= *size) { *r = 0; o = TL_CD_DONE; break; }
        if (*vbl - t0 > max_vbl) { o = TL_CD_STUCK; break; }
    }
    *spent = *vbl - t0;
    return o;
}

/* The step's check word: the RNG, and once the VBL counter is lockstep-owned the counter, both fade counters, the
 * pause flag and the exit-request timer (each 0 outside its use). */
static inline tl_u32 tl_check_word(tl_u32 rng, tl_u32 owned, tl_u32 vblcnt, tl_u32 fade0,
                                   tl_u32 fade1, tl_u32 pause, tl_u32 exitreq)
{
    if (!owned)
        return rng;
    return rng ^ vblcnt * 0x9E3779B1u ^ (fade0 ^ pause << 8) << 16 ^ (fade1 ^ exitreq << 8);
}

#endif
