/* lobby/main.c - SATURN ONLINE, the lobby-only disc: the call to the switchboard helper and the shared
 * online panel, with no game on the disc. A pick is loaded by the helper (MiSTer) or put in by hand. */

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#include <saturn_io/net.h>
#include <saturn_io/uart.h>

#include "nlc.h"
#include "panel.h"
#include "sbc.h"
#include "sbdte.h"
#include "screen.h"
#include "smpcpad.h"
#include "satret.h"

#define TITLE   "SATURN ONLINE"
#define TVSTAT  (*(volatile uint16_t*)0x25F80004u)

#ifndef LOBBY_VERSION
#define LOBBY_VERSION "dev"
#endif

/* ---- the frame clock sbc.c and nlc.c count with ---- */

uint32_t g_frames, g_fps = 60;
static bool g_last_vb;
static uint16_t g_held, g_prev = 0xFFFF, g_edges;     /* buttons held at boot are not presses */
static bool g_combo;                                  /* A+B+C+Start held: back to the Satiator menu */

/* Also samples the pad (INTBACK at the frame edge, collected later): sbc.c waits on the helper in here, and a
 * press made while it waits must not be lost. */
void tick_quiet(void)
{
    bool vb = (TVSTAT & 0x0008) != 0;
    if (vb && !g_last_vb) {
        g_frames++;
        if (!g_pad_busy && !(*(volatile uint8_t*)SMPC_SF & 1)) pad_begin();
    }
    g_last_vb = vb;
    if (g_pad_busy && !(*(volatile uint8_t*)SMPC_SF & 1)) {
        uint16_t now = pad_collect();
        g_edges |= (uint16_t)(now & ~g_prev);
        g_prev = g_held = now;
        if (pad_combo(now, g_frames)) g_combo = true;
    }
}

void tick(void) { tick_quiet(); }

bool before(uint32_t deadline) { return (int32_t)(g_frames - deadline) < 0; }

static void next_frame(void)
{
    uint32_t f = g_frames;
    while (f == g_frames) tick_quiet();
}

/* ---- the pad: presses, with the Satiator menu's d-pad repeat ---- */

static int repeat(int* held)
{
    int v = (*held)++;
    if (!v) return 1;
    v -= 30;
    if (v < 0) return 0;
    return (v > 0x20 && !(v & 1)) || !(v & 3);
}

static unsigned pad_presses(void)
{
    static const uint16_t dirs[4] = { PAD_UP, PAD_DOWN, PAD_LEFT, PAD_RIGHT };
    static const unsigned to[4] = { PANEL_UP, PANEL_DOWN, PANEL_LEFT, PANEL_RIGHT };
    static int held[4];
    uint16_t once = g_edges;
    g_edges = 0;
    if ((g_held & PAD_ABCS) == PAD_ABCS) once &= (uint16_t)~PAD_ABCS;     /* the menu combo, not presses */
    unsigned out = 0;
    for (int i = 0; i < 4; i++) {
        if (once & dirs[i]) { held[i] = 1; out |= to[i]; }
        else if (g_held & dirs[i]) { if (repeat(&held[i])) out |= to[i]; }
        else held[i] = 0;
    }
    if (once & PAD_A) out |= PANEL_A;
    if (once & PAD_B) out |= PANEL_B;
    if (once & PAD_C) out |= PANEL_C;
    if (once & PAD_START) out |= PANEL_START;
    if (once & (PAD_X | PAD_Y | PAD_Z | PAD_L | PAD_R)) out |= 0x100;    /* a touch for the idle timer only */
    return out;
}

/* ---- the call to the helper ---- */

static panel_t P;
static const panel_host_t k_host = { 0, 0, 0, 0, " None in the online folder", "v" LOBBY_VERSION, 0, 0, 0, 2,
                                     "Back to the Satiator menu", 0, 0 };
static bool g_open, g_on;
static int g_misses, g_retries;
static uint32_t g_retry_at, g_next_poll, g_loading_until;
static sb_dte_t g_dte = { SB_DTE_DEFAULT, SB_DTE_SRC_DEFAULT, 0 };   /* div: the UART's, the call's once answered */

static void on_frame(const uint8_t* p, uint16_t len, void* user) { (void)p; (void)len; (void)user; }

static void link_close(void)
{
    if (g_open) saturn_io_release();
    g_open = false;
}

static bool link_init(saturn_io_mode_t mode, const char* number)
{
    saturn_io_config_t cfg = SATURN_IO_DEFAULTS;
    link_close();
    cfg.profile = SATURN_IO_PROFILE_XBAND;
    cfg.on_frame = on_frame;
    cfg.mode = mode;
    cfg.dial_number = number;
    cfg.dial_timeout_secs = 30;
    cfg.advanced.use_irq = false;
    cfg.advanced.fixed_baud_divisor = g_dte.div;
    if (saturn_io_init(&cfg) != SATURN_IO_OK) return false;
    g_open = true;
    return true;
}

/* The same call at another divisor: the UART's own window, so no probe and no SMPC command. */
static bool link_redivide(uint16_t div)
{
    const saturn_uart16550_t* u = g_open ? saturn_io_get_uart() : 0;
    if (!u) return false;
    saturn_io_uart_addr_t a = { u->base, u->stride };
    g_dte.div = div;
    if (link_init(SATURN_IO_MODE_ANSWER, 0) && saturn_io_open_at(&a) == SATURN_IO_OK) return true;
    link_close();
    return false;
}

static void hang_up(void)
{
    nlc_escape();
    (void)nlc_cmd("ATH0", 0, 0);
    uint32_t end = g_frames + 3u * g_fps;
    while (before(end) && saturn_io_modem_dcd() == 1) { tick_quiet(); nlc_drain(); }
}

static void show(void) { panel_draw(&P, &screen_ops); }

static void down(const char* why, bool retry)
{
    link_close();
    g_on = false;
    panel_busy(&P, 0);
    panel_set_online(&P, 0, why, 0);
    g_retry_at = retry && g_retries < 3 ? g_frames + (5u << g_retries++) * g_fps : 0;
}

static bool hello(int tries)
{
    char name[13], dl[SB_DTE_LINE_MAX];
    if (!sbc_hello_as(SB_CAPS | PANEL_CAPS, tries, 0, TITLE, name)) return false;
    saturn_io_write_raw((const uint8_t*)dl, sb_dte_line(dl, &g_dte, 0));
    if (!(sbc_helper_caps & SB_CAP_LOBBY)) {
        sbc_bye(0);
        hang_up();
        down("This helper has no lobby", false);
        return true;
    }
    g_on = true;
    g_misses = g_retries = 0;
    g_next_poll = g_frames;
    panel_busy(&P, 0);
    panel_set_online(&P, 1, 0, name);
    return true;
}

static int reattach_hello(void)
{
    g_dte.tries++;
    sbc_reattach_marker();
    if (hello(2)) return 1;
    return sbc_error == SB_E_CALL_ENDED ? -1 : 0;
}

/* Re-attaches to a helper call left up (the MiSTer keeps it across a disc change), else dials the helper. */
static void connect(void)
{
    static bool s_later;
    bool first = !s_later;
    s_later = true;
    panel_busy(&P, "Connecting...");
    show();
    if (!link_init(SATURN_IO_MODE_ANSWER, 0) || saturn_io_open() != SATURN_IO_OK) {
        down("The modem did not answer", true);
        return;
    }
    if (saturn_io_modem_dcd() == 1) {
        if (first) {                        /* a call from before this program: its dialler's divisor */
            sb_dte_t h = { g_dte.div, SB_DTE_SRC_UNLATCHED, 0 };
            if (sb_dte_latches(saturn_io_get_uart(), g_dte.div)) sb_dte_read(&h);
            g_dte.src = h.src;
            if (h.div != g_dte.div && !link_redivide(h.div)) { down("The modem did not answer", true); return; }
        }
        uint16_t hint = g_dte.div;
        g_dte.tries = 0;
        if (sb_dte_reattach(hint, link_redivide, reattach_hello, &g_dte.div)) return;
        if (saturn_io_modem_dcd() == 1) hang_up();
        if (saturn_io_modem_dcd() == 1 && link_redivide(sb_dte_other(g_dte.div))) hang_up();
    }
    g_dte.div = SB_DTE_DEFAULT;
    g_dte.tries = 0;
    if (!link_init(SATURN_IO_MODE_DIAL, SB_HELPER_CODE) || saturn_io_open() != SATURN_IO_OK) {
        down("The modem did not answer", true);
        return;
    }
    (void)nlc_modem_reset(0);
    if (saturn_io_connect() != SATURN_IO_OK) {
        down("No helper answered on " SB_HELPER_CODE, true);
        return;
    }
    if (hello(4)) return;
    if (saturn_io_modem_dcd() == 1) hang_up();
    down("No helper answered on " SB_HELPER_CODE, true);
}

static void poll(void)
{
    int r = panel_poll(&P);
    g_next_poll = g_frames + g_fps / 2u;
    if (r == 0) {
        if (sbc_error == SB_E_CALL_ENDED || saturn_io_modem_dcd() != 1 || ++g_misses >= 4)
            down("The call to the helper ended", true);
        return;
    }
    g_misses = 0;
    if (r == 2) (void)sbc_unready();        /* a START is for a game's disc, never this one */
}

int main(void)
{
    g_fps = (TVSTAT & 0x0001) ? 50 : 60;
    screen_init();
    panel_init(&P, &k_host);
    connect();
    for (;;) {
        next_frame();
        int ev = panel_input(&P, pad_presses());
        if (g_combo) { g_combo = false; ev = PANEL_EV_EXIT; }
        if (ev == PANEL_EV_CALL) { g_retries = 0; connect(); }
        if (ev == PANEL_EV_EXIT) {             /* the helper ends the call on BYE: the menu's own call finds the line free */
            if (g_on && (sbc_helper_caps & SB_CAP_KEEP_LINE)) sbc_bye(SB_BYE_KEEP);
            else if (g_on) { sbc_bye(0); hang_up(); }
            link_close();
            g_on = false;
            /* A+B+C+Start held through the reset boots the BIOS CD player: wait for its release, at most 8 s. */
            for (uint32_t end = g_frames + 8u * g_fps; before(end) && (g_held & PAD_ABCS) == PAD_ABCS;) next_frame();
            int r = satiator_return();
            g_retries = 0;
            connect();
            panel_message(&P, "Online", r == -1 || r == -3 ? "No Satiator answered." : "The Satiator menu did not load.");
        }
        if (ev == PANEL_EV_NAMED && g_on) {
            if (sbc_set_name(panel_name(&P))) panel_set_online(&P, 1, 0, panel_name(&P));
            else panel_message(&P, "Online", "The helper did not take that name.");
        }
        if (ev == PANEL_EV_POLL && g_on) g_next_poll = g_frames;
        if (!g_on && g_retry_at && !before(g_retry_at)) { g_retry_at = 0; connect(); }
        if (g_on && !before(g_next_poll)) poll();
        if (panel_loading(&P) && !g_loading_until) g_loading_until = g_frames + 20u * g_fps;
        if (!panel_loading(&P)) g_loading_until = 0;
        else if (!before(g_loading_until)) {    /* the helper's load_core resets this console; it did not */
            panel_busy(&P, 0);
            panel_message(&P, "Online", "The disc did not load. Put it in.");
        }
        if (P.dirty) show();
    }
}
