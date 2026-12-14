/* oasis_logic.h -- The Legend of Oasis (USA) online rules as plain logic, shared by hook.c and host_test.c (NOTES.md).
 * Seat 1 is P1 (Leon), seat 2 P2 (the clone). */
#ifndef OASIS_LOGIC_H
#define OASIS_LOGIC_H

typedef unsigned char  os_u8;
typedef unsigned short os_u16;
typedef unsigned long  os_u32;

#define OS_SEATS     2
#define OS_MAGIC     0x4C53u    /* START's seed: 4C53 <seats> <pad bytes> (helper ls_start_seed) */
#define OS_WIDTH     2u
#define OS_BUTTONS   0xFFF8u    /* the wire: R L D U St A C B | R X Y Z L, active high */
#define OS_LEAVE     0x0F00u    /* St A C B */
#define OS_SYNC      0xFFFFu    /* helper LS_SYNC[2], LS_ABSENT[2]: no buttons */
#define OS_ABSENT    0xFFFEu
#define OS_NONE      0xF0u      /* a peripheral entry with nothing connected */
#define OS_MOVIE_CB  0x002EA0E8u    /* the attract movie's per-vblank callback (TH2.LOW) */

/* Seats in a lockstep START seed for this disc, 0 if it is not one (offline: the stock game). */
static inline os_u32 os_seats(os_u32 seed)
{
    os_u32 n = (seed >> 8) & 0xFF;

    if ((seed >> 16) != OS_MAGIC || (seed & 0xFF) != OS_WIDTH || n < 1 || n > OS_SEATS)
        return 0;
    return n;
}

/* This console's pad from the game's peripheral table (4 bytes an entry: id, size, two data bytes active low): the
   first connected entry, as the game's pad step takes it; a device that is not a pad (id not 0) has no buttons. */
static inline os_u16 os_local(const os_u8 *tab, os_u32 n)
{
    os_u32 i;

    for (i = 0; i < n; i++, tab += 4)
        if (tab[0] != OS_NONE)
            return tab[0] ? 0 : (os_u16)(~((os_u32)tab[2] << 8 | tab[3]) & OS_BUTTONS);
    return 0;
}

/* One field of this console's pad: its presses are kept for the next step; St A C B in this one field is the leave. */
static inline os_u32 os_field(os_u8 *leave, os_u32 acc, os_u32 pad)
{
    if ((pad & OS_LEAVE) == OS_LEAVE)
        *leave = 1;
    return acc | pad;
}

/* A step's pad (lsnet's LEAD leave is St A C B in it): presses from different fields never add up to all four. */
static inline os_u32 os_step_pad(os_u8 *leave, os_u32 acc, os_u32 pad)
{
    os_u32 p = os_field(leave, acc, pad);

    if (!*leave && (p & OS_LEAVE) == OS_LEAVE)
        p &= ~OS_LEAVE;
    return p;
}

/* A seat's bundle pad as a connected pad's table entry. The leave never reaches the game: its soft resets (held B C A
   Start) would end the session on every console. */
static inline void os_entry(os_u16 pad, os_u8 *e)
{
    if (pad == OS_SYNC || pad == OS_ABSENT)
        pad = 0;
    if ((pad & OS_LEAVE) == OS_LEAVE)
        pad &= (os_u16)~OS_LEAVE;
    e[0] = 0;
    e[1] = 2;
    e[2] = (os_u8)~(pad >> 8);
    e[3] = (os_u8)~pad;
}

/* The table and status the game's pad step reads for a run: seat k is entry k (P1, P2), seats past the session have
   nothing connected; status +1 is port 1's count, +3 port 2's. */
static inline void os_fill(const os_u16 *row, os_u32 seats, os_u8 *tab, os_u8 *stat)
{
    os_u32 i;

    for (i = 0; i < OS_SEATS; i++, tab += 4) {
        if (i < seats) {
            os_entry(row[i], tab);
        } else {
            tab[0] = OS_NONE;
            tab[1] = tab[2] = tab[3] = 0xFF;
        }
    }
    stat[0] = 0;
    stat[1] = OS_SEATS;
    stat[2] = stat[3] = 0;
}

/* The clone is brought back (spawn 0x06009BAC) when its slot is empty in play, as the Z menu's L+X tests only the
   slot (TH2.LOW 0x002E3484): field mode 2, P1 in play, HP above 0 (the Game Over banner has 0). */
static inline os_u32 os_spawn_due(os_u32 mode, os_u32 p1, os_u32 hp, os_u32 slot)
{
    return mode == 2 && p1 && hp && !slot;
}

/* The RNG seed: the session's on every console, else the game's own (0x12345678). */
static inline os_u32 os_srand_seed(os_u32 session, os_u32 sseed, os_u32 stock)
{
    return session ? sseed : stock;
}

static inline os_u32 os_movie(os_u32 cb)
{
    return cb == OS_MOVIE_CB;
}

/* A seat's bundle pad ends the movie: Start held (SYNC and ABSENT are no pad). */
static inline os_u32 os_movie_skip(os_u16 pad)
{
    return pad < OS_ABSENT && (pad & 0x0800u);
}

/* The check word the helper compares: the RNG's index and a word of its table, and P1's HP. */
static inline os_u32 os_hash(os_u32 idx, os_u32 w0, os_u32 hp)
{
    os_u32 v = idx ^ w0 ^ hp;

    v ^= v >> 16;
    v ^= v >> 8;
    return v ^ v >> 6;
}

/* ---- the online RAM patches (NOTES.md, Steps): applied only in a session, to 0TH2.BIN after the boot loads it and to
 * TH2.LOW each time the game loads it ---- */
#define OS_TRAP_VEC  0x30u
#define OS_TRAPA     (0xC300u | OS_TRAP_VEC)
#define OS_K_BRA     0u         /* a bf/bt that always branches: bra to the same place */
#define OS_K_SPIN    1u         /* a spin on a pad record: each load is one step after a vblank */
#define OS_K_VBL     2u         /* a vblank-counter wait in a loop with no frame flag: one step after a vblank */
#define OS_K_ERR     3u         /* an error screen's wait for a reset: back to Aether */

struct os_patch {
    os_u32 at;
    os_u16 stock;
    os_u16 kind;
};

/* The word a patch writes: a trap's trapa, or bra with the bf/bt's own displacement. */
static inline os_u16 os_online(const struct os_patch *p)
{
    return p->kind == OS_K_BRA ? (os_u16)(0xA000u | (p->stock & 0xFFu)) : (os_u16)OS_TRAPA;
}

#define OS_T(a, op, k) { a, op, k }
static const struct os_patch os_low[] = {
    { 0x002E347Cu, 0x8B15, OS_K_BRA },              /* the Z menu's L+X toggle: bf -> bra past spawn/removal */
    OS_T(0x002E33C6u, 0x6021, OS_K_SPIN),           /* Z menu: entry spin on P1's presses */
    OS_T(0x002E3562u, 0x6031, OS_K_SPIN),           /* Z menu: exit spin on P1's held */
    OS_T(0x002E3B60u, 0x6211, OS_K_SPIN),
    OS_T(0x002E3DB0u, 0x6031, OS_K_SPIN),
    OS_T(0x002E3F42u, 0x6101, OS_K_SPIN),
    OS_T(0x002E3FE2u, 0x6031, OS_K_SPIN),
    OS_T(0x002E4192u, 0x6301, OS_K_SPIN),
    OS_T(0x002E42AEu, 0x6031, OS_K_SPIN),
    OS_T(0x002E4C60u, 0x6031, OS_K_SPIN),
    OS_T(0x002E500Cu, 0x6031, OS_K_SPIN),
    OS_T(0x002E3532u, 0x6312, OS_K_VBL),            /* Z menu: its frame wait */
    OS_T(0x002E3DA2u, 0x6312, OS_K_VBL),
    OS_T(0x002E3FD6u, 0x6232, OS_K_VBL),
    OS_T(0x002E429Au, 0x6322, OS_K_VBL),
    OS_T(0x002E21E2u, 0x6321, OS_K_ERR),
    OS_T(0x002E231Cu, 0x6321, OS_K_ERR),
    OS_T(0x002E448Eu, 0x6031, OS_K_SPIN),           /* the box 0x002E4312 (save screen): spins with a call */
    OS_T(0x002E44C2u, 0x6321, OS_K_SPIN),
    OS_T(0x002E44D2u, 0x6031, OS_K_SPIN),
    OS_T(0x002E2760u, 0x6031, OS_K_SPIN),           /* the Start status menu's exit test: its loop has no frame */
};
static const struct os_patch os_krnl[] = {
    OS_T(0x06005D60u, 0x6231, OS_K_SPIN),
    OS_T(0x060060BAu, 0x6131, OS_K_SPIN),
    OS_T(0x06006140u, 0x6031, OS_K_SPIN),
    OS_T(0x06006362u, 0x6031, OS_K_SPIN),
    OS_T(0x06006410u, 0x6011, OS_K_SPIN),
    OS_T(0x060067A8u, 0x6031, OS_K_SPIN),
    OS_T(0x06006824u, 0x6031, OS_K_SPIN),
    OS_T(0x06006946u, 0x6031, OS_K_SPIN),
    OS_T(0x06006CFAu, 0x6122, OS_K_VBL),
    OS_T(0x06006F14u, 0x6132, OS_K_VBL),
    OS_T(0x06006F3Au, 0x6122, OS_K_VBL),
    OS_T(0x06006FB6u, 0x6232, OS_K_VBL),
    OS_T(0x06006E12u, 0x6031, OS_K_SPIN),           /* the script's page wait 0x06006DDA: its entry spin and its */
    OS_T(0x06006EAEu, 0x6321, OS_K_SPIN),           /* exit test; both loops call 0x06014D28, never a frame */
};
#define OS_N_LOW  ((int)(sizeof os_low / sizeof os_low[0]))
#define OS_N_KRNL ((int)(sizeof os_krnl / sizeof os_krnl[0]))

/* Every word must hold its stock value, else none is written: 0, or 1 + the first one that does not. */
static inline int os_apply(const struct os_patch *t, int n, os_u16 (*rd)(os_u32), void (*wr)(os_u32, os_u16))
{
    int i;

    for (i = 0; i < n; i++)
        if (rd(t[i].at) != t[i].stock)
            return i + 1;
    for (i = 0; i < n; i++)
        wr(t[i].at, os_online(&t[i]));
    return 0;
}

/* The trap site whose trapa is at pc, or -1. */
static inline int os_trap_find(const struct os_patch *t, int n, os_u32 pc)
{
    int i;

    for (i = 0; i < n; i++)
        if (t[i].at == pc && t[i].kind != OS_K_BRA)
            return i;
    return -1;
}

/* The load a trap stands in for (mov.b/w/l @Rm,Rn; byte and word sign-extend). rd(a, size 0/1/2) reads memory. */
static inline void os_load(os_u16 op, os_u32 *r, os_u32 (*rd)(os_u32, int))
{
    os_u32 n = (op >> 8) & 15, m = (op >> 4) & 15, v;
    int size = op & 3;

    v = rd(r[m], size);
    if (size == 0)
        v = (v & 0x80) ? (v | 0xFFFFFF00u) : (v & 0xFF);
    else if (size == 1)
        v = (v & 0x8000) ? (v | 0xFFFF0000u) : (v & 0xFFFF);
    r[n] = v & 0xFFFFFFFFu;
}

/* ---- the online saves: OASIS2ONSV0 (slot 0) is the session's shared save (patches/common/lssave.h); slots 1-2 and
 * OASIS2ONSYS are never found; slot writes are dropped; the host's own backup RAM alone takes SYS writes ---- */
#define OS_BUP_REAL      0      /* the BIOS's own call (no session save) */
#define OS_BUP_SHARED    1      /* lssave.h's ls_bup */
#define OS_BUP_NONE      2      /* not found */
#define OS_BUP_DROP      3      /* a write that is kept nowhere: 0 */
#define OS_BUP_HOSTWRITE 4      /* the host's BIOS write; every console answers 0 */
#define OS_B_STAT    3
#define OS_B_WRITE   4
#define OS_B_READ    5
#define OS_B_DELETE  6
#define OS_B_DIR     7
#define OS_B_SETDATE 10

static const os_u8 os_shared_name[12] = "OASIS2ONSV0";
static const os_u8 os_sys_name[12] = "OASIS2ONSYS";

static inline os_u32 os_name_is(const os_u8 *a, const os_u8 *b)
{
    os_u32 i;

    for (i = 0; i < 11; i++)
        if (a[i] != b[i])
            return 0;
    return 1;
}

static inline os_u32 os_bup_route(os_u32 on, os_u32 op, const os_u8 *name, os_u32 own)
{
    if (!on)
        return OS_BUP_REAL;
    if (op == OS_B_STAT || op == OS_B_SETDATE || os_name_is(name, os_shared_name))
        return OS_BUP_SHARED;
    if (op != OS_B_WRITE)
        return OS_BUP_NONE;
    return own && os_name_is(name, os_sys_name) ? OS_BUP_HOSTWRITE : OS_BUP_DROP;
}

/* ---- hook_boot's zero pass (D16): range i into lo/hi, 0 past the last; stops 1 KB under sp ---- */
#define OS_KRNL_END   0x06086C00u   /* 0TH2.BIN at 0x06004000, 535,552 bytes */
#define OS_HWRAM_END  0x06100000u
#define OS_LWRAM      0x00200000u
#define OS_LWRAM_END  0x00300000u

static inline os_u32 os_zero_range(os_u32 i, os_u32 sp, os_u32 *lo, os_u32 *hi)
{
    os_u32 cut = (sp - 0x400u) & ~3u;

    if (i == 0) {
        *lo = OS_KRNL_END;
        *hi = OS_HWRAM_END;
    } else if (i == 1) {
        *lo = OS_LWRAM;
        *hi = OS_LWRAM_END;
    } else {
        return 0;
    }
    if (*lo < sp && cut < *hi)              /* it reaches into the 1 KB under the stack pointer */
        *hi = cut > *lo ? cut : *lo;
    return 1;
}

#endif
