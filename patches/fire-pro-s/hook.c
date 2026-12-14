/* Fire Pro Wrestling S - 6Men Scramble (Japan) T-4308G V1.005 with kactusken's English: six consoles, one player
 * each, through the game's own six-player tap read (NOTES.md). The lockstep transport is patches/common/lsnet.h.
 * Addresses: 1ST.BIN (always resident at 0x06004000), measured in its disassembly (scratchpad LEDGER.md 2026-12-13). */
#include "fps_logic.h"

#define SBL_GETPER ((int (*)(unsigned char **, unsigned char **))0x0602DB24)
#define BUP_BOOT   ((void (*)(void))0x0601A9B8)     /* BUP_Init and the device choice, from main 0x06024DE0 */
#define GAME_ENTRY ((void (*)(void))0x06004000)

#define L(a)   (*(volatile unsigned long *)(a))
#define W16(a) (*(volatile unsigned short *)(a))
#define FRAMES     0x0605E538           /* +1 per frame function; an RNG input and the in-match parity */
#define RESEED     0x060CB1F8           /* 2ND's srand(FRAMES + RESEED) word (0x06088240), never initialised */
#define RAND       0x06056250           /* the C library's rand state */
#define BUP_DEVICE 0x060682E4
#define BUP_NONE   16                   /* the game's own no-save device: its writers return 16, its loader skips */
#define ABCS_TST   0x06004558           /* tst r2,r2 before bt/s past the A+B+C+START restart: sett skips it */
#define MAILBOX    ((volatile unsigned long *)0x06003FF8)   /* [0] session seed, [1] START seed 4C53 <seats> 02 */
#define MONITOR    0x06016398           /* 1ST's unused match monitor, to 0x06016E80: the hook's bss */
#define MONITOR_END 0x06016E80

#define LS_SEATS 6
#define LS_PADW  2
#define LS_TX_MASKED
#define LS_KEEPALIVE
#define LS_DROP_RESETS
#define LS_READ2                        /* ls_vbl.h's; the vblank-in reads the FIFO itself (ls_vbl_core) */
#ifdef HARNESS
volatile unsigned char mb[0xD0] __attribute__((aligned(4)));    /* rig/lsharness.py's mailbox, in the monitor's bss */
#define LS_MB    ((unsigned long)mb | 0x20000000)
#endif
#include "lsnet.h"
#include "ls_vbl.h"

static volatile unsigned char in_step;  /* the step is running: the vblank-in leaves the UART alone */

/* bss is in the match monitor (hook.ld), zeroed by hook_boot. */
static struct {
    unsigned long seed;
    fps_u16 absent;
    fps_u16 row[FPS_SEATS];
    unsigned char ports[4];
    unsigned char recs[FPS_NREC * FPS_REC];
} G;

static unsigned long ls_hash(void)
{
    unsigned long v = L(RAND) ^ L(FRAMES);

    v ^= v >> 16;
    v ^= v >> 8;
    return v ^ v >> 6;
}

/* The vblank-in, before the game's: every field the FIFO is read and, while the game loads, a keepalive goes. */
void ls_vbl_core(void)
{
    unsigned long sr;

    if (!S.armed || in_step)
        return;
    sr = ls_mask_irq();
    ls_rx();
    ls_keepalive();
    ls_unmask_irq(sr);
}

/* A session starts in the boot's BUP call, after 1ST's init and before the first frame: the game's random state from
   the session seed, its own A+B+C+START restart off (a player leaves by lsnet's leave). */
static void arm(void)
{
    fps_u32 f, r, x;

    fps_seed(G.seed, &f, &r, &x);
    L(FRAMES) = f;
    L(RESEED) = r;
    L(RAND) = x;
    if (W16(ABCS_TST) == 0x2228)
        W16(ABCS_TST) = 0x0018;
    ls_vbl_chain(LS_VEC_VBLANK_IN);
    ls_arm();
}

/* In place of the boot's BUP call (literal 0x06024EB8): in a session no backup RAM at all. */
void hook_bup_boot(void)
{
    if (S.seats && !S.armed)
        arm();
    if (S.seats) {
        L(BUP_DEVICE) = BUP_NONE;
        return;
    }
    BUP_BOOT();
}

/* In place of SBL's per-get in the pad step (literal 0x06005844), once per game frame in the vblank-out: this
   console's pad goes up, the run's bundle comes back as a six-player tap on port 1. */
int hook_getper(unsigned char **recs, unsigned char **ports)
{
    unsigned long sr;
    int i;
    int ret = SBL_GETPER(recs, ports);

    if (S.seats && !S.armed)                /* a pad step before the BUP call: the first one the game sees is the tap */
        arm();
    if (!S.armed)
        return ret;
    in_step = 1;
    ls_vbl_chain(LS_VEC_VBLANK_IN);
    S.local = fps_local(*ports, *recs);
    ls_leave_watch((S.local & LS_LEAVE) == LS_LEAVE);
    sr = ls_mask_irq();
    ls_next();
    ls_unmask_irq(sr);
    for (i = 0; i < FPS_SEATS; i++)
        G.row[i] = ls_pad_of(i);
    G.absent = fps_absent(G.absent, S.run, S.seats, G.row);
    fps_fill(G.ports, G.recs, G.absent, G.row);
    S.run++;
    in_step = 0;
    *recs = G.recs;
    *ports = G.ports;
    return ret;
}

extern unsigned long bss_start[], bss_end[];

static void zero(unsigned long *p, unsigned long *end, unsigned long sp)
{
    for (; p < end; p++)
        if ((unsigned long)p + 0x400 < sp || (unsigned long)p > sp + 0x100)
            *p = 0;
}

/* In place of the IP's jmp to 1ST.BIN (FPSIP.BIN's literal 0xE28): zero what the switchboard and the XBAND boot left
   above 1ST.BIN and in LWRAM, as a cold boot leaves it, and the match monitor (the hook's bss); take START's seed. */
void hook_boot(void)
{
    unsigned long sp;

    __asm__ volatile("mov r15,%0" : "=r"(sp));
    zero((unsigned long *)MONITOR, (unsigned long *)MONITOR_END, sp);
    zero(bss_start, bss_end, sp);
    if (ls_take_seed(MAILBOX[1]))
        G.seed = MAILBOX[0];
    MAILBOX[0] = MAILBOX[1] = 0;            /* a warm reset must not find it again */
    zero((unsigned long *)0x06056254, (unsigned long *)0x06100000, sp);
    zero((unsigned long *)0x00200000, (unsigned long *)0x00300000, sp);
    GAME_ENTRY();
}
