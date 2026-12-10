/* Winter Heat (USA) V1.001: 2-4 players online from the multitap mode (NOTES.md).
 * The lockstep transport is patches/common/lsnet.h. */

#define GAME_ENTRY ((void (*)(void))0x06004000)
#define VBL_CB     ((void (*)(void))0x060277EC)     /* the game's SGL vblank callback */
#define PAD_HIST   ((void (*)(void))0x0604C774)     /* per-field 3-deep pad history 0x0606D4B4 (the events' input) */
#define SOUND      ((void (*)(void))0x0603D6A6)     /* per-field voice and effect sequencing (timers 0x06062C88-) */
#define PALETTE    ((void (*)(void))0x06031F74)     /* per-field palette requests (flags 0x06062B4B-) */
#define FW_FADE    ((void (*)(void))0x06027948)     /* the callback's frame work: colour offsets, */
#define FW_WIPE    ((void (*)(void))0x06026AA4)     /* the line window wipe, */
#define FW_TABLE   ((void (*)(void))0x0602DB24)     /* a flagged table fill, */
#define FW_PADS    ((void (*)(void))0x06042C42)     /* and the pad tables 0x06062D5C- */
#define BIOS_BUP_INIT (*(void (**)(long, long, long))0x06000358)
#define BIOS_BUP_TBL  (*(unsigned long *)0x06000354)

#define B(a) (*(volatile unsigned char *)(a))
#define W(a) (*(volatile unsigned short *)(a))
#define L(a) (*(volatile unsigned long *)(a))
#define SGL_TABLE  0x0600FCA8                       /* SGL's Smpc_Peripheral: 30 records of 0x18 bytes */
#define FPF        0x060FFC12                       /* SGL: fields per frame (gbr+18) */
#define SGL_IDLE   0x060FFFCC                       /* SGL: slSynch's idle callback (gbr+972) */
#define FRAME_FLAG 0x06056D13                       /* set by the main loop: the next vblank runs the frame's pad work */
#define FIELDS     0x06061DC4                       /* +1 a field (the callback): the events' clock */
#define FIELDS109  0x06061DD0                       /* +109 a field */
#define MAILBOX    ((volatile unsigned long *)0x06003FF8)      /* [0] session seed, [1] START seed 4C53 <seats> 02 */
#define CD_HIRQ    0x25890008
#define CD_CR1     0x25890018

#define PLAYERS 4
#define PER_N   30
#define F1      0x0007              /* a pad's low bits: A C B that the frame's first field read otherwise */

#define T2 __attribute__((section(".text2")))
#define T2R __attribute__((section(".text2r")))

#define LS_SEATS   PLAYERS
#define LS_PADW    2
#define LS_RX_ATTR T2 __attribute__((noinline))
#define LS_PARTS
#define LS_FREEZE
#define LS_READ2                    /* says LS_CAP_READ2: hook_idle reads the FIFO through each field (no ls_read2 call) */
#define LS_IGR_DIAG                 /* ls_sysres reports Aether's guard and stub to the helper first (igrdiag.h) */
#define LS_PROBE   B(0x26061E37)    /* the main menu's cursor (rig/lagbench.py); used by PROBE=1 builds only */
#ifdef HARNESS
#define LS_MB      0x26003E00       /* rig/lsharness.py's mailbox, past the hook in the IP tail */
#define LS_PADLOG
#endif
#include "lsnet.h"

struct per {                        /* SGL PerDigital */
    unsigned char id, ext;
    unsigned short data, push, pull;
    unsigned long pad[4];
};

/* bss in the IP's security code below Aether's stub (hook.ld), zeroed by hook_boot. */
static struct {
    unsigned char off, ready;                          /* off: always 0, the callback's frame flag in a session */
    unsigned short f_any;                              /* this console's port 1 at every field since the last step */
    unsigned long seed, fc, f109;
    unsigned short held[PLAYERS];
    struct per tab[PER_N + 1];                         /* [0]: a player with no pad reads record -1 */
    unsigned short status[8];
    unsigned long idle;                                 /* SGL's idle callback before the session's */
#ifdef HARNESS
    unsigned long calls;                                /* slSynch calls since boot */
#endif
} G;

#ifdef HARNESS
const unsigned long MB_HARNESS = 0x06003E00;         /* hook.ld: the hook must end below it */
unsigned long phase_ring[64];                        /* rig/whphase.py: the frame work's state at each step's entry */
#define PRLOG(pr) do { ((volatile unsigned long *)(LS_MBP + 0x160))[G.calls & 31] = (pr); \
        *(volatile unsigned long *)(LS_MBP + 0x1E4) = G.calls + 1; } while (0)
#else
#define PRLOG(pr)
#endif

static unsigned long ls_hash(void)
{
    return ls_fold(L(0x060FFF3C) ^ L(0x06061DC8));     /* slRandom's state and the main loop's frame clock */
}

/* The drive's status code, and HIRQ's PEND (a CD-DA play ended): read in main-loop context, as the game's CDC calls. */
static unsigned long ls_part(int p)
{
    return p == 1 ? B(FPF) : p == 2 ? L(FIELDS) : (W(CD_CR1) >> 8 & 0x0F) | (W(CD_HIRQ) & 0x10);
}

/* SGL's idle callback (gbr+972, called in slSynch's wait for the vblank): the 16-byte FIFO is read through the frame,
   not only at the step (an event's frame is two fields). Main-loop context only: an interrupt touching the cart's UART
   could land inside the game's own A-bus (CD block) accesses. */
void hook_idle(void)
{
    ((void (*)(void))G.idle)();
    ls_rx();
}

/* A pad record SGL keeps (active low) -> R L D U St A C B | R X Y Z L 0 0 0, active high; 0 if none. */
static unsigned short digital(const volatile struct per *p)
{
    unsigned short v;

    if (p->id == 0xFF || (p->id & 0xF0) == 0xE0)
        return 0;
    v = (unsigned short)~p->data & 0xFFF8;
    if ((v & 0x3000) == 0x3000)             /* U and D together: never a pad the helper reserves */
        v &= ~0x2000;
    return v;
}

/* Seats 1-4 on the first four connectors of a tap on port 1; the rest of SGL's records empty. */
T2 static void fill(int first_field)
{
    unsigned short b, o;
    int i;

    for (i = 0; i < PLAYERS; i++) {
        volatile struct per *p = &G.tab[i + 1];
        if (i >= S.seats)
            continue;
        b = ls_pad_of(i);
        if (b == LS_PAD_SYNC || b == LS_PAD_ABSENT)
            b = 0;
        if (first_field)
            b ^= (b & F1) << 8;
        b &= 0xFFF8;
        o = G.held[i];
        p->data = (unsigned short)~b;
        p->push = (unsigned short)~(b & ~o);
        p->pull = (unsigned short)~(o & ~b);
        G.held[i] = b;
    }
}

/* Literals a session points elsewhere: the callback's frame flag and field counts, the per-field and frame work a
   session runs at a step instead (pad history, sound, palette requests), the title's countdown to the attract demo, and
   the A+B+C+Start exit's mask (0x0700 -> U+D: a press no pad makes). */
#define NLIT 8
static const unsigned long lits[NLIT] T2R = { 0x06027884, 0x060278A0, 0x060278A4, 0x06027894, 0x0602789C,
                                               0x06027898, 0x06028BEC, 0x06025340 };
static const unsigned long stock[NLIT] T2R = { FRAME_FLAG, FIELDS, FIELDS109, 0x0604C774, 0x0603D6A6, 0x06031F74,
                                                0x00100000, 0x00090700 };

/* Every game read of SGL's pad records and status goes through these (mkwh.py): SGL's own outside a session. */
unsigned long hook_per, hook_stat;

static void nop(void)
{
}

T2 static void patch(int on)
{
    unsigned int i;

    for (i = 0; i < NLIT; i++)
        L(lits[i]) = !on ? stock[i] : i == 0 ? (unsigned long)&G.off : i == 1 ? (unsigned long)&G.fc :
                     i == 2 ? (unsigned long)&G.f109 : i == 6 ? 0x7FFFFFFF : i == 7 ? 0x00093000 : (unsigned long)nop;
}

static void disarm(void)
{
    L(SGL_IDLE) = G.idle;
    patch(0);
    hook_per = SGL_TABLE;
    S.armed = 0;
    S.seats = 0;
}

static void arm(void);
void hook_idle(void);

/* A session's input step, at every slSynch: the run's bundle becomes SGL's records, the per-field pad history and
   the field counts advance by the frame's fields, and the frame's work runs if the main loop flagged it. */
T2 void synch_step(unsigned long caller, unsigned long sp)
{
    int n, k;

#ifdef HARNESS
    if (caller == 0x0602786E)               /* the game's wait-a-frame wrapper: log its caller */
        caller = L(sp + 8) | 1;
    PRLOG(caller);
    G.calls++;
#else
    (void)caller;
    (void)sp;
#endif
    if (S.seats && !S.armed && G.ready)
        arm();
    if (!S.armed)
        return;
#ifdef HARNESS
    for (n = *(volatile long *)(LS_MBP + 0x1F0); n > 0; n--)    /* rig/whphase.py: a late step */
        __asm__ volatile("");
    {
        unsigned long h = 0, a;

        for (a = 0x06062D58; a < 0x06062D98; a += 4)
            h = (h << 5 | h >> 27) ^ L(a);
        for (a = 0x06061DE0; a < 0x06061E00; a += 4)
            h = (h << 5 | h >> 27) ^ L(a);
        phase_ring[S.run & 63] = h;
    }
#endif
    /* SGL refreshes its record after a frame's last vblank-in: read here, it is the pad both fields of the next frame
       would sample. A C B seen only at a vblank-in since the last step go up too. */
    n = digital((const volatile struct per *)SGL_TABLE);
    S.local = (unsigned short)n | ((G.f_any & ~n & ~S.up_pad) & 0x0700);
    G.f_any = (unsigned short)n;
    ls_next();
    if (!S.seats) {
        disarm();
        return;
    }
    n = B(FPF);
    for (k = 1; k <= n; k++) {
        fill(k < n);
        PAD_HIST();
        SOUND();
        PALETTE();
    }
    if (!n)
        fill(0);
    L(FIELDS) += n;
    L(FIELDS109) += 109 * n;
    if (B(FRAME_FLAG)) {
        FW_FADE();
        FW_WIPE();
        FW_TABLE();
        FW_PADS();
    }
    B(FRAME_FLAG) = 0;
    LS_SNAP();
    S.run++;
}

T2 static void arm(void)
{
    int i;

    for (i = 0; i <= PER_N; i++) {              /* empty connectors read as no buttons too */
        G.tab[i].id = i && i <= S.seats ? 0x02 : 0xFF;
        G.tab[i].data = G.tab[i].push = G.tab[i].pull = 0xFFFF;
    }
    hook_per = (unsigned long)(G.tab + 1);
    L(0x060FFF3C) = G.seed;                 /* slRandom's state (SGL gbr+0x33C) */
    L(FIELDS) = L(FIELDS109) = 0;
    for (i = 0; i < 4 * 3; i++)
        W(0x0606D4B4 + 2 * i) = 0;
    G.idle = L(SGL_IDLE);
    L(SGL_IDLE) = (unsigned long)hook_idle;
    patch(1);
    ls_arm();
    S.r2 = 1;
}

/* In place of the title's first call once its 30-frame fade-in is done: lockstep starts at the next slSynch. */
void hook_title(long a)
{
    G.ready = 1;
    ((void (*)(long))0x06027112)(a);
}

/* In place of the game's vblank callback (SGL, every vblank-in): this console's port 1 is sampled each field. */
void hook_vbl(void)
{
    const volatile struct per *p = (const volatile struct per *)SGL_TABLE;

    if (S.armed)
        G.f_any |= digital(p);
    if (!ls_waiting())
        VBL_CB();
}

/* The shared save (a lockstep session): the switchboard leaves the host's WINTER_HEAT at SAVE_STAGE, hook_boot moves
   it here, and the game's backup RAM calls see one internal device holding exactly it. */
#define SAVE_MAGIC 0x53415631       /* "SAV1" */
#define SAVE_MAX   0x8C8
struct shared_save {
    unsigned long magic;
    unsigned short len, pad;        /* len 0: the host has no save */
    unsigned char dir[36];          /* BupDir: name 12, comment 11, language, date, datasize, blocksize */
    unsigned char data[SAVE_MAX];
};
#define SAVE ((struct shared_save *)0x06002D48)     /* the IP's area code and AIP, past Aether's stub; mkwh.py */
#define SAVE_STAGE ((struct shared_save *)0x002FC000)
#define BUP_NON 1
#define BUP_NOT_FOUND 5

T2 static int shared(void)
{
    return S.seats && SAVE->magic == SAVE_MAGIC;
}

T2 static int named(const unsigned char *want)
{
    int i;

    if (!SAVE->len)
        return 0;
    for (i = 0; i < 11 && want[i]; i++)
        if (want[i] != SAVE->dir[i])
            return 0;
    return 1;
}

T2 static void copy(volatile unsigned char *d, const volatile unsigned char *s, int n)
{
    while (n--)
        *d++ = *s++;
}

T2 static unsigned long blocks(unsigned long size)
{
    unsigned long n = 1;

    for (size += 36; size > 30; size -= 60)
        n++;
    return n;
}

T2 static long bup_none(void)
{
    return BUP_NON;
}

T2 static long bup_stat(long dev, unsigned long size, unsigned long *tb)
{
    unsigned long free = 0x1FE - (SAVE->len ? blocks(SAVE->len) : 0);

    if (dev)
        return BUP_NON;
    tb[0] = 0x8000;
    tb[1] = 0x200;
    tb[2] = 0x40;
    tb[3] = 58 * free - 30;
    tb[4] = free;
    tb[5] = tb[3] > size ? (tb[3] - size) >> 6 : 0;
    return 0;
}

T2 static long bup_write(long dev, const unsigned char *dir, const unsigned char *data, long witch)
{
    unsigned long size = (unsigned long)dir[28] << 24 | (unsigned long)dir[29] << 16 | dir[30] << 8 | dir[31];

    (void)witch;
    if (dev)
        return BUP_NON;
    if (size > SAVE_MAX)
        return 4;
    copy(SAVE->dir, dir, 36);
    copy(SAVE->data, data, (int)size);
    SAVE->len = (unsigned short)size;
    return 0;
}

T2 static long bup_read(long dev, const unsigned char *name, unsigned char *data)
{
    if (dev)
        return BUP_NON;
    if (!named(name))
        return BUP_NOT_FOUND;
    copy(data, SAVE->data, SAVE->len);
    return 0;
}

/* BUP_Dir: the shared save is the only file. */
T2 static long bup_dir(long dev, const unsigned char *name, unsigned short tbsize, unsigned char *dir)
{
    if (dev)
        return -BUP_NON;
    if (!named(name))
        return 0;
    if (tbsize)
        copy(dir, SAVE->dir, 36);
    return 1;
}

T2 static unsigned long bup_setdate(void)
{
    const unsigned char *d = SAVE->dir + 24;

    return (unsigned long)d[0] << 24 | (unsigned long)d[1] << 16 | d[2] << 8 | d[3];
}

/* The BIOS's table (*0x06000354), entries 0-10: the game calls Stat, Write, Read, Dir and SetDate. */
static const unsigned long bup_fake[11] T2R = {
    (unsigned long)bup_none, (unsigned long)bup_none, (unsigned long)bup_none, (unsigned long)bup_stat,
    (unsigned long)bup_write, (unsigned long)bup_read, (unsigned long)bup_none, (unsigned long)bup_dir,
    (unsigned long)bup_none, (unsigned long)bup_none, (unsigned long)bup_setdate,
};

unsigned long hook_bup_tbl;

T2 static void hook_bup_init(long lib, long work, long cfg)
{
    if (!shared()) {
        BIOS_BUP_INIT(lib, work, cfg);
        hook_bup_tbl = BIOS_BUP_TBL;
        return;
    }
    hook_bup_tbl = (unsigned long)bup_fake;
}

const unsigned long hook_bup_init_ptr = (unsigned long)hook_bup_init;

extern unsigned long bss_start[], bss_end[];

T2 static void zero(unsigned long *p, unsigned long *end, unsigned long sp)
{
    for (; p < end; p++)
        if ((unsigned long)p + 0x400 < sp || (unsigned long)p > sp + 0x100)
            *p = 0;
}

/* In place of the AIP's jsr to 00EXEC.EXE: take START's seed, move the shared save out of low RAM, zero the RAM the
   switchboard and the XBAND boot left (the game clears none of it), enter the game. */
T2 void hook_boot(void)
{
    unsigned long sp;

    __asm__ volatile("mov r15,%0" : "=r"(sp));
    zero(bss_start, bss_end, sp);
    if (ls_take_seed(MAILBOX[1]))
        G.seed = MAILBOX[0];
    MAILBOX[0] = MAILBOX[1] = 0;
    hook_per = SGL_TABLE;
    hook_stat = 0x0600FA94;
    if (S.seats) {                          /* records' dates: SGL's RTC fixed at 1998-01-05 12:00 */
        G.status[2] = 0x1998;
        G.status[3] = 0x0105;
        G.status[4] = 0x1200;
        hook_stat = (unsigned long)G.status;
    }
    SAVE->magic = 0;
    if (S.seats && SAVE_STAGE->magic == SAVE_MAGIC && SAVE_STAGE->len <= SAVE_MAX)
        copy((volatile unsigned char *)SAVE, (const volatile unsigned char *)SAVE_STAGE,
             8 + (SAVE_STAGE->len ? 36 + SAVE_STAGE->len : 0));
    zero((unsigned long *)0x06059800, (unsigned long *)0x06100000, sp);
    zero((unsigned long *)0x00200000, (unsigned long *)0x00300000, sp);
    GAME_ENTRY();
}

const unsigned long hook_boot_ptr = (unsigned long)hook_boot;

/* In place of slSynch's first 10 bytes (mkwh.py): a session's step, then slSynch's own first instructions. The step
   keeps MACH/MACL: slMulFX clobbers them and the game keeps MACL across calls. 0x060107A0: slSynch past the 10 bytes. */
__asm__(
    ".section .text.hook_synch,\"ax\"\n"
    ".global _hook_synch\n"
    "_hook_synch:\n"
    "    sts.l   pr,@-r15\n"
    "    sts.l   mach,@-r15\n"
    "    sts.l   macl,@-r15\n"
    "    mov.l   2f,r1\n"
    "    mov.l   @(8,r15),r4\n"
    "    mov     r15,r5\n"
    "    jsr     @r1\n"
    "    add     #8,r5\n"
    "    lds.l   @r15+,macl\n"
    "    lds.l   @r15+,mach\n"
    "    mov     #0,r0\n"
    "    mov.b   r0,@(168,gbr)\n"
    "    mov.b   r0,@(166,gbr)\n"
    "    mov.l   3f,r1\n"
    "    jmp     @r1\n"
    "    mov.l   @(72,gbr),r0\n"
    "    .align 2\n"
    "2:  .long   _synch_step\n"
    "3:  .long   0x060107A0\n"
    ".text\n"
);
