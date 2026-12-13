/* ker4_logic.h -- the four-console rules as pure logic (no addresses), shared by hook.c and host_test.c. Console k's
 * pad is seat k and player k; a seat absent at run 0, or past the session's count, is a CPU player. */
#ifndef KER4_LOGIC_H
#define KER4_LOGIC_H

typedef unsigned char  k4_u8;
typedef unsigned short k4_u16;
typedef unsigned int   k4_u32;

#define K4_NP         4         /* seats */
#define K4_MAGIC      0x4C53u   /* START's seed: 4C53 <seats> <pad bytes> (helper ls_start_seed) */
#define K4_WIDTH      2u
#define K4_BUTTONS    0xFFF8u   /* SGL PER_DGT: R L D U St A C B | R X Y Z L */
#define K4_START      0x0800u
#define K4_A          0x0400u
#define K4_C          0x0200u
#define K4_B          0x0100u
#define K4_LEAVE      (K4_START | K4_A | K4_B | K4_C)
#define K4_BARRIER    0xFFFFu   /* helper LS_SYNC[2] */
#define K4_ABSENT     0xFFFEu   /* helper LS_ABSENT[2]: no console in this seat at the start */

/* Seats in a lockstep START seed for this disc, 0 if it is not one (offline: the stock K10a game). */
static inline k4_u32 k4_seats(k4_u32 seed)
{
    k4_u32 n = (seed >> 8) & 0xFF;

    if ((seed >> 16) != K4_MAGIC || (seed & 0xFF) != K4_WIDTH || n < 1 || n > K4_NP)
        return 0;
    return n;
}

/* The pad records SGL accepts as a pad: digital, 3D pad, wheel, mission stick, mouse. */
static inline k4_u32 k4_valid_id(k4_u32 id)
{
    return id == 0x02 || id == 0x13 || id == 0x15 || id == 0x16 || id == 0x34;
}

/* This console's pad: the first valid record, active high, or 0 with none. */
static inline k4_u16 k4_local(const k4_u8 *ids, const k4_u16 *data, k4_u32 n)
{
    k4_u32 i;

    for (i = 0; i < n; i++)
        if (k4_valid_id(ids[i]))
            return (k4_u16)(~data[i] & K4_BUTTONS);
    return 0;
}

/* Seats present from the start: one bit per seat of the session, less any seat the run-0 bundle marks absent. */
static inline k4_u32 k4_present(k4_u32 seats, k4_u32 run, const k4_u16 *row, k4_u32 present)
{
    k4_u32 i;

    if (run == 0) {
        present = (1u << seats) - 1;
        for (i = 0; i < seats; i++)
            if (row[i] == K4_ABSENT)
                present &= ~(1u << i);
    }
    return present;
}

/* Player i's buttons from a bundle: none for a seat not present, a sync mark or an absent mark. */
static inline k4_u32 k4_buttons(const k4_u16 *row, k4_u32 present, k4_u32 i)
{
    if (i >= K4_NP || !(present & (1u << i)) || row[i] == K4_BARRIER || row[i] == K4_ABSENT)
        return 0;
    return row[i] & K4_BUTTONS;
}

/* One field of this console's pad: its presses are kept for the next step; St A C B in this one field is the leave. */
static inline k4_u32 k4_field(k4_u8 *leave, k4_u32 acc, k4_u32 pad)
{
    if ((pad & K4_LEAVE) == K4_LEAVE)
        *leave = 1;
    return acc | pad;
}

/* A step's pad (lsnet's LEAD leave is St A C B in it): presses from different fields never add up to all four. */
static inline k4_u32 k4_step_pad(k4_u8 *leave, k4_u32 acc, k4_u32 pad)
{
    k4_u32 p = k4_field(leave, acc, pad);

    if (!*leave && (p & K4_LEAVE) == K4_LEAVE)
        p &= ~K4_LEAVE;
    return p;
}

/* ---- the host's online save (the switchboard's --save block: magic, data length, own, BupDir, data) ---- */
#define K4_SAVE_MAGIC 0x53415631u   /* "SAV1" */
#define K4_SAVE_LEN   92u           /* MENU's record 0x06018BA0..0x06018BFB; its loader takes datasize 92 only */
#define K4_SAVE_SUM   9u            /* the byte that holds its checksum */

/* MENU's record checksum (0x06021804): the 92 bytes but the checksum byte, summed, plus 26. */
static inline __attribute__((always_inline)) k4_u8 k4_save_sum(const volatile k4_u8 *rec)
{
    k4_u32 i, s = 26;

    for (i = 0; i < K4_SAVE_LEN; i++)
        if (i != K4_SAVE_SUM)
            s += rec[i];
    return (k4_u8)s;
}

/* A shared save MENU's loader (0x06021854) would take: the block is there, 92 bytes, its checksum right. */
static inline __attribute__((always_inline)) k4_u32 k4_save_ok(k4_u32 magic, k4_u32 len, const volatile k4_u8 *data)
{
    return magic == K4_SAVE_MAGIC && len == K4_SAVE_LEN && data[K4_SAVE_SUM] == k4_save_sum(data);
}

/* ---- hook_boot's zero pass (D16) ----
 * At the kernel's entry the K10a stub had zeroed LWRAM and 0x060170E8-0x06100000 but for its own body, what lay at
 * 0x060EEC00-0x060EF000, XBLIBNET and the glue (the hook). Here every console zeroes all of it but the mailbox's 16
 * bytes and the hook's image (0x060F6000 to image_end), so the RAM the game reads before writing is alike on all.
 * The range holding the stack pointer stops 1 KB below it. Range i into lo/hi; 0 past the last. */
#define K4_KERNEL_END  0x060170E8u  /* the retail kernel /0 at 0x06004000 (78,056 bytes) */
#define K4_MAILBOX_LO  0x060F3BF0u  /* the session seed 0x060F3BF8, START's seed 0x060F3BFC */
#define K4_MAILBOX_HI  0x060F3C00u
#define K4_HOOK_BASE   0x060F6000u
#define K4_HWRAM_END   0x06100000u
#define K4_LWRAM       0x00200000u
#define K4_LWRAM_END   0x00300000u

static inline __attribute__((always_inline)) k4_u32 k4_zero_range(k4_u32 i, k4_u32 image_end, k4_u32 sp,
                                                                  k4_u32 *lo, k4_u32 *hi)
{
    k4_u32 cut = (sp - 0x400u) & ~3u;

    if (i == 0) {
        *lo = K4_KERNEL_END;
        *hi = K4_MAILBOX_LO;
    } else if (i == 1) {
        *lo = K4_MAILBOX_HI;
        *hi = K4_HOOK_BASE;
    } else if (i == 2) {
        *lo = image_end;
        *hi = K4_HWRAM_END;
    } else if (i == 3) {
        *lo = K4_LWRAM;
        *hi = K4_LWRAM_END;
    } else {
        return 0;
    }
    if (*lo < sp && cut < *hi)              /* it reaches into the 1 KB under the stack pointer */
        *hi = cut > *lo ? cut : *lo;
    return 1;
}

#endif
