/* Guardian Heroes (USA) MK-81035 V1.002: stand-in pads for slots 2-6 of the multitap read (step 1, one console). */

typedef struct {
    unsigned char id, size;
    unsigned short data;            /* active low, as SBL delivers it */
} per_rec;

typedef struct {
    unsigned long step;             /* applied when the step count reaches this */
    unsigned short pad;             /* active high */
    unsigned char slot;             /* 0-5, or SLOT_AUTO: pad != 0 turns scripted bots on */
    unsigned char unused;
} sched_ev;

typedef int (*getper_fn)(per_rec **recs, unsigned char **ports);
typedef void (*step_fn)(void);
typedef int (*load_fn)(const char *name, void *addr);
#define SBL_GETPER ((getper_fn)0x060155C2)
#define PAD_STEP   ((step_fn)0x0600731A)
#define RNG_STATE  (*(volatile unsigned long *)0x0601D6A0)
#define LOAD_FILE  ((load_fn)0x06009124)
#define OVL_BASE   ((unsigned long *)0x06060000)
#define OVL_CLEAR  ((unsigned long *)0x060F8000)   /* CHR.BIN data lives above */
#define DEMO_NAME  ((const char *)0x0601C0B4)      /* "DEMO.BIN" in 0KRNL's overlay table */

#define PAD_RIGHT 0x8000
#define PAD_LEFT  0x4000
#define PAD_DOWN  0x2000
#define PAD_UP    0x1000
#define PAD_A     0x0400
#define PAD_C     0x0200
#define PAD_B     0x0100

#define PLAYERS   6
#define SCHED_MAX 256
#define SLOT_AUTO 0xFF

/* bss lies in the IP tail, which ships as zeros; nothing else clears it. The rig pokes the volatile ones. */
volatile unsigned char bot_mode;    /* 0 idle, 1 scripted, 2 bot_pad, 3 every slot from sched at steps */
volatile unsigned long steps;
volatile unsigned short bot_pad[PLAYERS];
volatile unsigned short sched_n;
volatile unsigned long rtc_seed;    /* what the game would have seeded the RNG with */
volatile unsigned long game_seed = 0x47480001;
volatile sched_ev sched[SCHED_MAX] __attribute__((section(".sched")));

static per_rec recs[12];
static unsigned char ports[4];
static per_rec real;
static unsigned short held[PLAYERS];
static unsigned short sched_i;
static unsigned char autobots;
static const char *last_ovl;

static unsigned short bot(int i, unsigned long f)
{
    static const unsigned short dirs[4] = { PAD_RIGHT, PAD_DOWN, PAD_LEFT, PAD_UP };
    static const unsigned short acts[3] = { PAD_A, PAD_B, PAD_C };
    unsigned short b = dirs[((f >> 5) + (unsigned long)i) & 3];
    if (((f + (unsigned long)i * 11) & 31) < 3)
        b |= acts[((f >> 5) + (unsigned long)i) % 3];
    return b;
}

static unsigned short pad_for(int i)
{
    switch (bot_mode) {
    case 1: return i ? bot(i, steps) : 0;
    case 2: return i ? bot_pad[i] : 0;
    case 3: return held[i] | (i && autobots ? bot(i, steps) : 0);
    }
    return 0;
}

static void fill(int step)
{
    int i;

    recs[0].id = real.id;
    recs[0].size = real.size;
    recs[0].data = bot_mode == 3 && step ? (unsigned short)~held[0] : real.data;
    for (i = 1; i < 12; i++) {
        recs[i].id = real.id;
        recs[i].size = i < PLAYERS ? real.size : 0;
        recs[i].data = (unsigned short)~(i < PLAYERS ? pad_for(i) : 0);
    }
    ports[0] = 0x10;                /* a six-player tap on port 1, nothing on port 2 */
    ports[1] = PLAYERS;
    ports[2] = 0xF0;
    ports[3] = 0;
}

/* In place of SBL's per-get, from the vblank-out pad read 0x060072F4. Readers outside the pad step (movie skip)
   see the real pad in slot 0. */
int hook_getper(per_rec **r, unsigned char **p)
{
    int ret = SBL_GETPER(r, p);

    if (*r) {
        real.id = (*r)[0].id;
        real.size = (*r)[0].size;
        real.data = (*r)[0].data;
        fill(0);
        *r = recs;
        *p = ports;
    }
    return ret;
}

/* In place of the game's pad step 0x0600731A, called from vblank-in once per game frame. */
void hook_step(void)
{
    steps++;
    while (sched_i < sched_n && sched_i < SCHED_MAX && sched[sched_i].step <= steps) {
        if (sched[sched_i].slot == SLOT_AUTO)
            autobots = sched[sched_i].pad != 0;
        else if (sched[sched_i].slot < PLAYERS)
            held[sched[sched_i].slot] = sched[sched_i].pad;
        sched_i++;
    }
    fill(1);
    PAD_STEP();
}

/* In place of the file load in the overlay dispatcher 0x0600443C. The movie player leaves timing-dependent
   buffers behind, which later overlays read uninitialised, so the overlay area is cleared after it. */
int hook_ovl(const char *name, void *addr)
{
    unsigned long *p;

    if (last_ovl == DEMO_NAME && addr == OVL_BASE)
        for (p = OVL_BASE; p < OVL_CLEAR; p++)
            *p = 0;
    last_ovl = name;
    return LOAD_FILE(name, addr);
}

/* In place of the boot's srand(RTC day/hour/second) at 0x06004094: every console must seed alike. */
void hook_srand(unsigned long seed)
{
    rtc_seed = seed;
    RNG_STATE = game_seed;
}
