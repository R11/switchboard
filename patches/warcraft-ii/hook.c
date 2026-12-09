/* WarCraft II (USA) for two Saturns: an XBAND game library in RC2's XBLIBNET slot (0x002D0200). The glue reaches the
 * network only through the dispatch table at lib + 0x80; each XBExchangeGameData goes up as one transport slot. */
typedef unsigned char  u8;
typedef unsigned short u16;
typedef unsigned int   u32;

static volatile u8 t_leave;        /* our player leaves: every packet says LEAD LS_LEAVING */

#define LS_SEATS 2
#define LS_PADW  12                 /* LS_TRANSPORT */
#define LS_DROP_RESETS
#define LS_LEAVE_OF(pad) t_leave
#define LS_READ2
#define LS_VBL_NO_MAC               /* test_wc2: nothing here touches MACH/MACL */
#include "lsnet.h"
#include "ls_vbl.h"
#include "run.h"

#define REG16(a) (*(volatile u16 *)(a))
#define TVSTAT   0x25F80004UL          /* VDP2: bit 3 VBLANK */

/* The front end leaves the session seed at MAILBOX[0] and START's seed at MAILBOX[1] (mkdisc.py --mailbox 002E5DBC),
 * above the glue's _end in RC2's LWRAM free tail; mkwc2.py cuts them out of the stub's zero pass. */
#define MAILBOX      ((volatile u32 *)0x002E5DB8UL)
#define START_SEED   ((u32)LS_MAGIC << 16 | 2u << 8 | LS_TRANSPORT)
#define WC2_PAD      0x060FCFBCUL      /* port 1, active high (Start A C B = 0x0F00), written every field */
#define LIB_Q        8u                /* gameDataQueueSize: the pair of exchange k comes back at exchange k + LIB_Q */
#define SEAT_RUNS    8u                /* runs with the other console's slot before its seat is taken as known */
#define SEAT_ALONE   600u              /* runs whose bundles never carry the other console: it is gone */
#define SEAT_FIELDS  (3u * 3600u)      /* fields for the whole seat handshake */
#define GONE_RUNS    30u               /* runs in a row with the other console's slot idle: it left */
#define LEAVE_FIELDS 720u              /* leaving: the helper's RESET within 12 s (LS_STOP_S is 8 s), else SYSRES */

/* XBANDLIB.H */
#define XB_NETWORK_GAME     2
#define XB_LOCAL_GAME       0
#define XB_SESSION_CLOSED   (-405)
#define XB_MISMATCHED_SIZES (-713)
#define XB_ENTRIES          32

struct xb_info {
    u16 gameDataQueueSize, roundTripLatency, packetSize, errorRecoveriesCount, badPacketCount, noDataCount,
        redialCount, overrunErrorCount, parityErrorCount, frameErrorCount;
    u32 bytesReadCount, bytesWrittenCount, packetCount;
};

/* At lib + 0x200: XBGetInfo's struct (the glue checks it lies in the library), and at lib + 0x226/0x227 the receive
 * ring indices the glue's masked-load drain watches (here the received byte count, twice: never full). */
struct lib_fixed {
    struct xb_info info;
    u8 pad[0x26 - sizeof(struct xb_info)];
    volatile u8 widx, ridx;
};
_Static_assert(sizeof(struct xb_info) == 32, "XBInfo per XBANDLIB.H");
__attribute__((section(".fixed"))) struct lib_fixed lib_fixed;

static struct ch C;
static struct seat Seat;
static u32 t_game, t_init, t_open, t_closed, t_seat, t_peer, t_sseed, t_xchg, t_gone, t_leave_at;
static volatile u32 t_active;      /* in a session */
static volatile u32 t_busy;        /* the main context is inside lsnet: the VBL task leaves the UART alone */
#define BUSY(v) do { __asm__ volatile("" : : : "memory"); t_busy = (v); __asm__ volatile("" : : : "memory"); } while (0)
volatile u32 t_fields;             /* VBL task calls */
static void (*t_errcb)(u32);

static void leave_start(void)
{
    if (!t_leave) {
        t_leave = 1;
        t_leave_at = t_fields;
    }
}

/* One run: our slot up, the run's bundle in, the other console's slot to the channel. A+B+C+Start held on our pad,
 * or the other console gone (its slot idle), is a leave: the helper then ends the game and resets the console. */
static void __attribute__((noinline)) run_once(void)
{
    if ((REG16(WC2_PAD) & 0x0F00) == 0x0F00)
        leave_start();
    BUSY(1);
    run_begin(&C);
    if (!ls_have())
        ls_wait();
    run_end(&C, &Seat, t_peer);
    BUSY(0);
    t_gone = run_peer_idle(&Seat, t_peer) ? t_gone + 1 : 0;
    if (t_gone >= GONE_RUNS)
        leave_start();
}

static u32 x_nop(void)
{
    return 0;
}

/* XBInitXBAND: a network game when the front end left a 2-seat transport START; the seat comes from the bundles. */
static u32 x_init(void)
{
    u32 seed, st, t0;

    if (t_init)
        return t_game;
    t_init = 1;
    t_sseed = MAILBOX[0];
    seed = MAILBOX[1];
    MAILBOX[0] = MAILBOX[1] = 0;                /* a reset must not find it again */
    t_game = XB_LOCAL_GAME;
    if (seed != START_SEED || !ls_take_seed(seed))
        return t_game;
    ch_init(&C);
    BUSY(1);
    ls_arm();
    BUSY(0);
    t_active = 1;
    t0 = t_fields;
    while ((st = run_seat(&Seat, SEAT_RUNS)) == SEAT_UNKNOWN) {
        if ((!Seat.masks && S.run >= SEAT_ALONE) || t_fields - t0 >= SEAT_FIELDS)
            ls_sysres();                        /* the glue's watchdog is not armed yet: never wait here for good */
        run_once();
    }
    if (st == SEAT_WATCHER) {                   /* this game has no watching console */
        t_active = 0;
        return t_game;
    }
    t_seat = st;
    t_peer = st ^ 1u;
    t_game = XB_NETWORK_GAME;
    return t_game;
}

static u32 x_master(void)
{
    return t_game == XB_NETWORK_GAME && t_seat == 0;
}

static u32 x_open(u32 size, u32 rate)
{
    (void)rate;                                 /* the glue paces its own calls */
    if (t_game != XB_NETWORK_GAME)
        return (u32)XB_SESSION_CLOSED;
    if (size != CH_W)
        return (u32)XB_MISMATCHED_SIZES;
    t_open = 1;
    return 0;
}

/* XBExchangeGameData: our packet k goes in, the pair of exchange k - LIB_Q comes back (before that, the pair of
 * exchange 0: XBLIBNET primes its queue with each side's first packet). Blocks until the other's packet is here. */
static u32 x_exchange(u32 local, u32 m, u32 s)
{
    u32 k = C.count;

    if (!t_open || t_closed)
        return (u32)XB_SESSION_CLOSED;
    while (!ch_room(&C))
        run_once();
    ch_put(&C, (const u8 *)local);
    t_xchg++;
    run_once();
    k = k < LIB_Q ? 0 : k - LIB_Q;
    while (!ch_ready(&C, k))
        run_once();
    ch_pair(&C, k, t_seat == 0, (u8 *)m, (u8 *)s);
    return 0;
}

static u32 x_info(void)
{
    struct xb_info *i = &lib_fixed.info;

    i->gameDataQueueSize = LIB_Q;
    i->roundTripLatency = (u16)((C.lat << 1) + 2);
    i->packetSize = CH_W;
    i->errorRecoveriesCount = (u16)C.rewinds;
    i->badPacketCount = S.aux[LS_RX_BAD];
    i->noDataCount = S.aux[LS_STALLS];
    i->overrunErrorCount = (u16)S.ovr;
    i->bytesReadCount = S.rxn;
    i->bytesWrittenCount = S.txn;
    i->packetCount = t_xchg;
    return (u32)i;
}

static u32 x_errcb(u32 cb)
{
    t_errcb = (void (*)(u32))cb;
    return 0;
}

/* The other V-Blank edge, before the game's handler: the field's second read. */
void ls_vbl_core(void)
{
    if (t_active && !t_busy)
        ls_vbl_read2();
}

/* XBVBLTask, every field: the FIFO is read and the up queue drains (the helper's pacing assumes a read a field),
 * unless the main context is inside lsnet. No keepalive: the helper's quiet rules arm only after a hook's first. */
static u32 x_vbl(void)
{
    static u32 vec;

    t_fields++;
    if (t_active && !t_busy) {
        if (!vec)                               /* the glue may call this at either edge: chain the other, once */
            vec = REG16(TVSTAT) & 8 ? LS_VEC_VBLANK_OUT : LS_VEC_VBLANK_IN;
        ls_vbl_chain(vec);
        ls_rx();
        lib_fixed.widx = lib_fixed.ridx = (u8)S.rxn;
    }
    if (t_leave && t_fields - t_leave_at >= LEAVE_FIELDS)
        ls_sysres();
    return 0;
}

static u32 x_close(void)
{
    t_closed = 1;
    return 0;
}

/* After XBCloseSession (the glue's exchanged quit, both consoles past its END barrier): LEAD LS_LEAVING on every
 * packet, the held bundles stepped through, until the helper's RESET; the call gone or LEAVE_FIELDS: SYSRES. */
static void __attribute__((noreturn)) leave(void)
{
    u32 t1 = t_fields, spins = 0, again = 1;

    leave_start();
    BUSY(1);
    for (;;) {
        ls_rx();
        (void)run_leave(again);
        again = 0;
        if (!(ls_rd(LS_MSR) & 0x80) || t_fields - t_leave_at >= LEAVE_FIELDS)
            ls_sysres();
        if (t_fields - t1 >= 30u) {             /* say it again every 30 fields until the RESET */
            t1 = t_fields;
            again = 1;
        }
        if (++spins >= 0x40000u) {              /* the VBL task stopped (a masked caller): count polls instead */
            spins = 0;
            t_fields++;
        }
    }
}

/* After XBCloseSession: leave(). Otherwise (the glue's halter): DTR off, so the other console's helper ends the game;
 * this one keeps its halter screen for the photo. */
static u32 x_hangup(void)
{
    if (t_closed)
        leave();
    BUSY(1);
    LS_UART[16] = LS_UART[16] & 0xFE;           /* MCR: DTR off */
    LS_QUIRK = 0;
    t_active = 0;
    BUSY(0);
    return 0;
}

static u32 x_seed(void)
{
    return t_sseed;
}

static const char lib_name[] = "AETHER";

static u32 x_name(void)
{
    return (u32)lib_name;
}

/* lib + 0x80 (hook.ld), XBANDLIB.H's indices. */
__attribute__((section(".table"))) u32 (*const lib_table[XB_ENTRIES])() = {
    [0] = x_nop, [1] = x_nop, [2] = x_nop, [3] = x_nop, [4] = x_nop, [5] = x_nop, [6] = x_nop,
    [7] = (u32 (*)())x_exchange, [8] = x_info, [9] = x_init,
    [10] = x_name, [11] = x_name, [12] = x_name, [13] = x_name,
    [14] = x_master, [15] = x_close, [16] = x_seed, [17] = x_nop, [18] = x_nop,
    [19] = (u32 (*)())x_errcb, [20] = x_nop, [21] = x_nop, [22] = x_nop, [23] = x_vbl, [24] = x_nop,
    [25] = x_nop, [26] = x_nop, [27] = x_nop, [28] = (u32 (*)())x_open, [29] = x_hangup, [30] = x_hangup,
    [31] = x_nop,
};
