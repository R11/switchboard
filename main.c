/* switchboard: replaces XBAND OS on an XBAND disc. Connects, agrees role/seed/names
 * with the peer switchboard, then leaves the machine as XBAND OS does and enters the game.
 * With a helper (sbc.h) the name and game live on its control channel; otherwise, on a daemon
 * that speaks AT*NL (nlc.h), one call is kept across disc changes. */

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#include <saturn_io/at.h>
#include <saturn_io/net.h>
#include <saturn_app/scene.h>
#include <saturn_app/widgets/keyboard.h>

#include "lobby/screen.h"
#include "nlc.h"
#include "panel.h"
#include "sbc.h"
#include "smpcpad.h"
#include "ui.h"
#include "xos_launch.h"
#include "bupraw.h"
#include "satret.h"
#include "satlaunch.h"

#define REG8(a)  (*(volatile uint8_t*)(a))
#define REG16(a) (*(volatile uint16_t*)(a))
#define VDP2_REG(off) REG16(0x25F80000u + (off))
#define TVSTAT        VDP2_REG(0x04)

/* ---- payload appended by mkdisc.py (big-endian, layout shared with it) ---- */

typedef struct {
    char     magic[4];          /* "FDP2"; "FDP3": the mailbox address follows fld_size; "FDP4": then the save */
    uint32_t game_id;           /* GAMEINFO's, for the record */
    uint32_t match_id;          /* this disc's identity in SIOF and AT*NLG */
    uint16_t dir_fid;
    uint8_t  track;
    uint8_t  n_direct;
    char     title[32];
    char     dial[24];
    char     wait[24];
    char     direct[4][24];
    char     name[12];
    uint32_t lib_size, ip_size, fld_size;
} fd_payload_t;

extern const uint8_t __payload[];
static const fd_payload_t* P;
static const uint8_t *g_lib, *g_ip, *g_fld;
static uint32_t g_mailbox = XOS_LOCAL_SEED;
static uint32_t g_session_seed;
/* FDP4: a lockstep session shares the host's save of this name (the hook reads it at g_save_addr) */
static char     g_save_name[12];
static uint32_t g_save_addr;
static uint16_t g_save_max;
static uint8_t  g_save[BUPRAW_DIR + 0x1000];
static int      g_save_len = -1;

static uint32_t align4(uint32_t v) { return (v + 3u) & ~3u; }

static bool payload_ok(void)
{
    P = (const fd_payload_t*)__payload;
    const uint8_t* end = __payload + sizeof(fd_payload_t);
    if (memcmp(P->magic, "FDP3", 4) == 0 || memcmp(P->magic, "FDP4", 4) == 0) {
        g_mailbox = (uint32_t)end[0] << 24 | (uint32_t)end[1] << 16 | (uint32_t)end[2] << 8 | end[3];
        end += 4;
        if (P->magic[3] == '4') {
            memcpy(g_save_name, end, 11);
            g_save_addr = (uint32_t)end[12] << 24 | (uint32_t)end[13] << 16 | (uint32_t)end[14] << 8 | end[15];
            g_save_max = (uint16_t)(end[16] << 8 | end[17]);
            if (g_save_max > sizeof(g_save) - BUPRAW_DIR) return false;
            end += 20;
        }
    } else if (memcmp(P->magic, "FDP2", 4) != 0) {
        return false;
    }
    g_lib = end;
    g_ip  = g_lib + align4(P->lib_size);
    g_fld = g_ip + align4(P->ip_size);
    return P->lib_size >= XOS_RECORD_SIZE && P->ip_size >= 0x200 && P->fld_size > 0;
}

/* ---- display: rows of text, or a screen's own scene, lowered by ui.c ---- */

#define COLS 40
#define ROWS 14            /* text rows, drawn on every other cell row */
#define C_WHITE  UI_WHITE
#define C_GREEN  UI_GREEN
#define C_RED    UI_RED
#define C_YELLOW UI_YELLOW
#define C_CYAN   UI_CYAN
#define C_GREY   UI_DIM

static char          g_text[ROWS][COLS];
static uint16_t      g_color[ROWS];
static lobby_scene_t g_scene;
static bool          g_scene_own;     /* a screen fills g_scene itself; g_text is not shown */
static bool          g_dirty = true;
static bool          g_panel;         /* the shared online panel owns the screen (VDP1): VDP2 text is not drawn */
static uint16_t      g_n_shown = 0xFFFF;

static void text_init(void)
{
    ui_init();
    for (int r = 0; r < ROWS; r++) {
        memset(g_text[r], ' ', COLS);
        g_color[r] = C_WHITE;
    }
}

static void scene_text(int col, int row, int pal, const char* s, int n)
{
    char b[LOBBY_TEXT_MAX_LEN];
    if (n > (int)LOBBY_TEXT_MAX_LEN - 1) n = LOBBY_TEXT_MAX_LEN - 1;
    memcpy(b, s, (size_t)n);
    b[n] = '\0';
    lobby_scene_text(&g_scene, (uint8_t)col, (uint8_t)row, (uint8_t)pal, b);
}

static void text_to_scene(void)
{
    lobby_scene_clear(&g_scene, UI_BG);
    for (int r = 0; r < ROWS; r++) {
        int n = COLS;
        while (n > 0 && g_text[r][n - 1] == ' ') n--;
        int head = n < COLS ? n : COLS - 1;      /* a scene text holds 39 characters */
        if (head) scene_text(0, r * 2, g_color[r], g_text[r], head);
        if (n > head) scene_text(head, r * 2, g_color[r], g_text[r] + head, n - head);
    }
}

static void present(void)
{
    static lobby_text_t shown[LOBBY_SCENE_MAX_TEXTS];
    if (!g_dirty || g_panel) return;
    g_dirty = false;
    if (!g_scene_own) text_to_scene();
    size_t bytes = g_scene.n_texts * sizeof(lobby_text_t);
    if (g_scene.n_texts == g_n_shown && memcmp(shown, g_scene.texts, bytes) == 0) return;
    memcpy(shown, g_scene.texts, bytes);
    g_n_shown = g_scene.n_texts;
    ui_lower(&g_scene);
}

/* From the panel's VDP1 screen back to VDP2 text (the keyboard, the menus without a lobby helper). */
static void text_again(void)
{
    screen_off();
    g_panel = false;
    ui_init();
    g_n_shown = 0xFFFF;
    g_dirty = true;
    present();
}

typedef struct { char b[COLS]; int n; } line_t;

static void ls(line_t* l, const char* s) { while (*s && l->n < COLS) l->b[l->n++] = *s++; }
static void lsn(line_t* l, const char* s, int max) { while (max-- && *s && l->n < COLS) l->b[l->n++] = *s++; }
static void lc(line_t* l, char c) { if (l->n < COLS) l->b[l->n++] = c; }
static void lx(line_t* l, uint32_t v, int digits)
{
    while (digits--) lc(l, "0123456789ABCDEF"[(v >> (digits * 4)) & 0xF]);
}
static void lput(int row, uint16_t color, const line_t* l)
{
    g_dirty = true;
    memset(g_text[row], ' ', COLS);
    memcpy(g_text[row], l->b, (size_t)l->n);
    g_color[row] = color;
}
static void sput(int row, uint16_t color, const char* s)
{
    line_t l = { .n = 0 }; ls(&l, s); lput(row, color, &l);
}

/* ---- frame clock ---- */

uint32_t g_frames, g_fps = 60;
static bool g_last_vb;

static uint16_t pad_read(void);
static bool     g_pad_tick;               /* tick() collects presses for pad_pressed() */
static uint16_t g_pad_prev = 0xFFFF, g_pad_edges;

static void pad_edges(uint16_t now)
{
    g_pad_edges |= (uint16_t)(now & ~g_pad_prev);
    g_pad_prev = now;
}

void tick(void)
{
    bool vb = (TVSTAT & 0x0008) != 0;
    if (vb && !g_last_vb) {
        g_frames++;
        if (g_pad_tick) pad_edges(pad_read());   /* INTBACK early in VBLANK; drawing comes after */
        present();
    }
    g_last_vb = vb;
}

/* Never waits on the SMPC: the INTBACK is started at the edge and collected on a later call. */
void tick_quiet(void)
{
    bool vb = (TVSTAT & 0x0008) != 0;
    if (vb && !g_last_vb) {
        g_frames++;
        if (g_pad_tick && !g_pad_busy && !(REG8(SMPC_SF) & 1)) pad_begin();
    }
    g_last_vb = vb;
    if (g_pad_busy && !(REG8(SMPC_SF) & 1)) pad_edges(pad_collect());
}

bool before(uint32_t deadline) { return (int32_t)(g_frames - deadline) < 0; }

static void wait_frames(uint32_t n)
{
    uint32_t end = g_frames + n;
    while (before(end)) tick();
}

/* ---- the pad (smpcpad.c) ---- */

/* Either port's digital or 3D pad; the bench's virtual pad may sit on port 2. */
static uint16_t pad_read(void)
{
    if (!smpc_idle()) return 0;
    if (g_pad_busy) pad_edges(pad_collect());
    pad_begin();
    if (!smpc_idle()) { g_pad_busy = false; return 0; }
    return pad_collect();
}


/* ---- peer agreement: role, seed, names (both peers run this) ---- */

#define MSG_LEN 30
#define ROLE_UNDECIDED 2    /* re-attached to a held call: the larger seed becomes master */
#define MSG_MENU 0x01       /* sender is on an AT*NL v2 daemon and goes to the menu after connecting */

typedef struct {
    uint8_t  state;              /* 0 hello, 1 seen you, 2 seen you at >= 1 */
    uint8_t  master;
    uint8_t  flags;              /* MSG_MENU */
    uint32_t game_id, seed;
    char     name[13];
} peer_msg_t;

static void put32(uint8_t* p, uint32_t v)
{
    p[0] = (uint8_t)(v >> 24); p[1] = (uint8_t)(v >> 16); p[2] = (uint8_t)(v >> 8); p[3] = (uint8_t)v;
}
static uint32_t get32(const uint8_t* p)
{
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | p[3];
}
static uint16_t sum16(const uint8_t* p, int n)
{
    uint16_t s = 0x5A5A;
    while (n--) s = (uint16_t)((s << 1 | s >> 15) + *p++);
    return s;
}

static void msg_send(const peer_msg_t* m)
{
    uint8_t b[MSG_LEN];
    memset(b, 0, sizeof(b));
    memcpy(b, "SIOF", 4);
    b[4] = m->state;
    b[5] = m->master;
    b[6] = m->flags;
    put32(b + 8, m->game_id);
    put32(b + 12, m->seed);
    memcpy(b + 16, m->name, 12);
    uint16_t s = sum16(b, MSG_LEN - 2);
    b[28] = (uint8_t)(s >> 8);
    b[29] = (uint8_t)s;
    saturn_io_write_raw(b, MSG_LEN);
}

static uint8_t g_win[MSG_LEN];
static int     g_win_n;
static bool    g_saw_ppp;

/* Feeds one byte; returns true when the last MSG_LEN bytes are a valid message. */
static bool msg_feed(uint8_t v, peer_msg_t* out)
{
    if (g_win_n == MSG_LEN) memmove(g_win, g_win + 1, MSG_LEN - 1);
    else g_win_n++;
    g_win[g_win_n - 1] = v;
    if (g_win_n >= 4 && g_win[g_win_n - 4] == 0x7E && g_win[g_win_n - 3] == 0xFF &&
        g_win[g_win_n - 2] == 0x7D && g_win[g_win_n - 1] == 0x23)
        g_saw_ppp = true;    /* an XBAND OS peer opening its PPP exchange */
    if (g_win_n < MSG_LEN || memcmp(g_win, "SIOF", 4) != 0) return false;
    uint16_t s = (uint16_t)((g_win[28] << 8) | g_win[29]);
    if (s != sum16(g_win, MSG_LEN - 2)) return false;
    out->state = g_win[4];
    out->master = g_win[5];
    out->flags = g_win[6];
    out->game_id = get32(g_win + 8);
    out->seed = get32(g_win + 12);
    memcpy(out->name, g_win + 16, 12);
    out->name[12] = '\0';
    g_win_n = 0;
    return true;
}

typedef enum { AGREE_OK, AGREE_TIMEOUT, AGREE_XOS_PEER, AGREE_SAME_ROLE, AGREE_OTHER_GAME,
               AGREE_NO_CALL, AGREE_CALL_ENDED } agree_t;

static const char* agree_name(agree_t a)
{
    return a == AGREE_XOS_PEER ? "PEER RUNS XBAND OS" : a == AGREE_SAME_ROLE ? "SAME ROLE" :
           a == AGREE_OTHER_GAME ? "OTHER GAME" : a == AGREE_CALL_ENDED ? "THE CALL ENDED" : "TIMEOUT";
}

enum { R_TITLE, R_GAME, R_BLANK1, R_OPT0, R_OPT1, R_OPT2, R_OPT3, R_OPT4, R_OPT5,
       R_BLANK2, R_STATUS, R_RESULT, R_PEER, R_LAST };
static int r_status = R_STATUS, r_result = R_RESULT, r_peer = R_PEER;

static char g_me[13];        /* our name: sent to the peer and put in the record */

static uint32_t make_seed(void)
{
    uint32_t s = (g_frames * 2654435761u) ^ ((uint32_t)VDP2_REG(0x0A) << 16) ^ VDP2_REG(0x08);
    for (const char* p = g_me; *p; p++) s = s * 31u + (uint8_t)*p;
    return s ? s : 1;
}

/* decide: role unknown (held call); both sides pass ROLE_UNDECIDED and compare seeds.
 * *peer_menu: the peer also sent MSG_MENU (both go to the menu instead of launching). */
static agree_t agree(bool* master, bool decide, uint32_t* seed, char peer_name[13], bool* peer_menu)
{
    peer_msg_t me = { .state = 0, .master = decide ? ROLE_UNDECIDED : (*master ? 1 : 0),
                      .flags = peer_menu && *peer_menu ? MSG_MENU : 0,
                      .game_id = P->match_id, .seed = *seed };
    peer_msg_t in;
    uint8_t buf[32];
    uint32_t deadline = g_frames + 25u * g_fps, next_tx = g_frames, linger_end = 0, frame = g_frames;
    bool done = false, had_dcd = false;
    int nc = 0;

    memcpy(me.name, g_me, 12);
    g_win_n = 0;
    g_saw_ppp = false;
    sput(r_status, C_YELLOW, "  AGREEING WITH PEER");

    present();
    for (;;) {
        tick_quiet();
        int n = saturn_io_read_raw(buf, sizeof(buf));
        for (int i = 0; i < n; i++) {
            nc = buf[i] == (uint8_t)"NO CARRIER"[nc] ? nc + 1 : buf[i] == 'N';
            if (nc == 10) return AGREE_CALL_ENDED;
            if (!msg_feed(buf[i], &in)) continue;
            if (in.game_id != P->match_id) return AGREE_OTHER_GAME;
            if (decide) {
                if (in.master != ROLE_UNDECIDED) return AGREE_SAME_ROLE;
                if (in.seed == me.seed) {
                    me.seed = me.seed * 1103515245u + 12345u + g_frames;
                    me.state = 0;
                    continue;
                }
                *master = me.seed > in.seed;
                *seed = *master ? me.seed : in.seed;
            } else {
                if (in.master == me.master) return AGREE_SAME_ROLE;
                if (in.master) *seed = in.seed;
            }
            memcpy(peer_name, in.name, 13);
            if (peer_menu) *peer_menu = (me.flags & in.flags & MSG_MENU) != 0;
            uint8_t want = (uint8_t)(in.state >= 1 ? 2 : 1);
            if (want > me.state) {
                me.state = want;
                msg_send(&me);
                next_tx = g_frames + g_fps / 2;
            } else if (done && in.state < 2) {
                msg_send(&me);   /* peer has not finished: answer, never initiate */
            }
        }
        /* The daemon sends CONNECT before it reaches the peer; a failed call then drops DCD. */
        if (frame != g_frames) {
            frame = g_frames;
            int dcd = saturn_io_modem_dcd();
            if (dcd == 1) had_dcd = true;
            else if (dcd == 0 && had_dcd) return AGREE_CALL_ENDED;
        }
        if (!done && me.state == 2) {
            done = true;
            linger_end = g_frames + 2u * g_fps;
        }
        if (done) {
            if (!before(linger_end)) return AGREE_OK;
            continue;
        }
        if (!before(next_tx)) {
            msg_send(&me);
            next_tx = g_frames + g_fps / 2;
        }
        if (!before(deadline)) return g_saw_ppp ? AGREE_XOS_PEER : AGREE_TIMEOUT;
    }
}

/* ---- connect ---- */

static void on_status(const char* msg, void* user)
{
    (void)user;
    line_t l = { .n = 0 };
    ls(&l, "  "); ls(&l, msg);
    lput(r_status, C_YELLOW, &l);
    present();
}

static void on_frame(const uint8_t* p, uint16_t len, void* user) { (void)p; (void)len; (void)user; }

static char g_init[SATURN_IO_AT_CMD_MAX], g_redial[SATURN_IO_AT_CMD_MAX];

static void cat3(char* out, const char* a, const char* b, const char* c)
{
    out[0] = '\0';
    strncat(out, a, SATURN_IO_AT_CMD_MAX - 1);
    strncat(out, b, SATURN_IO_AT_CMD_MAX - 1 - strlen(out));
    strncat(out, c, SATURN_IO_AT_CMD_MAX - 1 - strlen(out));
}

static char g_result[COLS + 1];

static void fail(const char* what, const char* why)
{
    line_t l = { .n = 0 };
    ls(&l, what); ls(&l, why);
    lput(r_result, C_RED, &l);
    memcpy(g_result, l.b, (size_t)l.n);
    g_result[l.n] = '\0';
    present();
}

static void launch(bool master, const char* number, uint32_t seed, const char* peer_name, bool online,
                   bool keep_call, bool local_game)
{
    line_t l = { .n = 0 };
    ls(&l, "PEER "); lsn(&l, peer_name, 12); ls(&l, "  SEED "); lx(&l, seed, 8);
    lput(r_peer, C_GREEN, &l);
    l.n = 0;
    ls(&l, "  LAUNCHING "); lsn(&l, P->title, 26);
    lput(r_status, C_CYAN, &l);
    present();
    wait_frames(2);

    if (master) {
        cat3(g_init, SATURN_IO_AT_DIAL_INIT, "", "");
        cat3(g_redial, SATURN_IO_AT_DIAL_PREFIX, number, "");
    } else {
        cat3(g_init, SATURN_IO_AT_WAIT_INIT, "DT", number);
    }

    static char local_name[13], remote_name[13];
    memcpy(local_name, g_me, 12);
    memcpy(remote_name, peer_name, 12);
    xos_launch_t lp = {
        .lib = g_lib, .lib_size = P->lib_size,
        .ip = g_ip, .ip_size = P->ip_size,
        .fld = g_fld, .fld_size = P->fld_size,
        .game_id = P->game_id, .seed = seed,
        .dir_fid = P->dir_fid, .track = P->track,
        .master = master,
        .local_name = local_name, .remote_name = remote_name,
        .redial_cmd = master ? g_redial : 0,
        .init_cmd = g_init,
        .keep_call = keep_call,
        .local_game = local_game,
        .mailbox = g_mailbox,
        .session_seed = g_session_seed,
        .save_addr = g_save_addr,
        .save = g_save_len >= 0 ? g_save : 0,
        .save_len = g_save_len,
    };
    if (online && saturn_io_handover() != SATURN_IO_OK) { fail("HANDOVER FAILED", ""); return; }
    if (g_panel) screen_off();
    (void)smpc_idle();
    if (g_pad_busy) (void)pad_collect();     /* sends the INTBACK break if one is owed */
    xos_launch(&lp);
}

/* Dial or wait, then agree. Anything but AGREE_NO_CALL leaves the call up. */
static agree_t session(bool master, const char* number, uint32_t* seed, char peer_name[13], bool* menu)
{
    saturn_io_config_t cfg = SATURN_IO_DEFAULTS;
    line_t l = { .n = 0 };

    sput(r_result, C_GREY, "");
    sput(r_peer, C_GREY, "");
    ls(&l, master ? "  DIAL " : "  WAIT "); ls(&l, number);
    lput(r_status, C_YELLOW, &l);
    present();

    cfg.profile = SATURN_IO_PROFILE_XBAND;
    cfg.on_frame = on_frame;
    cfg.on_status = on_status;
    cfg.mode = master ? SATURN_IO_MODE_DIAL : SATURN_IO_MODE_ANSWER;
    cfg.dial_number = number;
    cfg.dial_timeout_secs = master ? 40 : 150;
    cfg.advanced.use_irq = false;
    if (saturn_io_init(&cfg) != SATURN_IO_OK) { fail("INIT FAILED", ""); return AGREE_NO_CALL; }

    saturn_io_status_t st = saturn_io_connect();
    if (st != SATURN_IO_OK) {
        fail("NO CALL: ", saturn_io_status_name(st));
        saturn_io_shutdown();
        return AGREE_NO_CALL;
    }
    sput(r_result, C_GREEN, "CONNECTED");

    *seed = make_seed();
    return agree(&master, false, seed, peer_name, menu);
}

/* ---- the role menu, for a modem or daemon without AT*NL ---- */

static const uint16_t k_direct_btn[4] = { PAD_C, PAD_X, PAD_Y, PAD_Z };
static const char*    k_direct_lbl[4] = { "C", "X", "Y", "Z" };

static void legacy_session(bool master, const char* number)
{
    char peer_name[13] = "PEER";
    uint32_t seed;
    agree_t a = session(master, number, &seed, peer_name, 0);
    if (a == AGREE_NO_CALL) return;
    if (a == AGREE_OK) { launch(master, number, seed, peer_name, true, false, false); return; }
    if (a == AGREE_CALL_ENDED) fail("NO CALL: ", "NO CARRIER");
    else fail("NO AGREEMENT: ", agree_name(a));
    saturn_io_disconnect();
    saturn_io_shutdown();
}

/* Set when a helper dial found a line that never answered, or a call left up was not the helper's: a helper may be
 * there, its line still taken by the call a reset dropped (a DreamPi notices that only ~20 s later). */
static bool g_helper_expected;
static bool helper_call_again(int tries);
static bool to_satiator(void);
static void __attribute__((noreturn)) helper_main(void);

static void show_menu(void)
{
    line_t l = { .n = 0 };
    sput(R_TITLE, C_CYAN, "SWITCHBOARD");
    ls(&l, "GAME "); lsn(&l, P->title, 32);
    lput(R_GAME, C_WHITE, &l);
    l.n = 0;
    if (g_helper_expected) ls(&l, "A  CALL THE HELPER " SB_HELPER_CODE);
    else { ls(&l, "A  DIAL "); lsn(&l, P->dial, 24); }
    lput(R_OPT0, C_WHITE, &l);
    l.n = 0; ls(&l, "B  WAIT "); lsn(&l, P->wait, 24); lput(R_OPT1, C_WHITE, &l);
    for (int i = 0; i < 4; i++) {
        l.n = 0;
        if (i < P->n_direct) {
            ls(&l, k_direct_lbl[i]); ls(&l, "  DIAL "); lsn(&l, P->direct[i], 24);
        } else if (i == P->n_direct && g_helper_expected) {
            ls(&l, k_direct_lbl[i]); ls(&l, "  DIAL "); lsn(&l, P->dial, 24);
        }
        lput(R_OPT2 + i, C_WHITE, &l);
    }
    sput(R_BLANK2, C_WHITE, "R  BACK TO THE SATIATOR MENU");
}

static void __attribute__((noreturn)) legacy_menu(void)
{
    memcpy(g_me, P->name, 12);
    g_me[12] = '\0';
    for (int r = 0; r < ROWS; r++) sput(r, C_WHITE, "");
    show_menu();
    sput(R_STATUS, C_GREY, "  CHOOSE A ROLE");
    present();

    uint16_t prev = 0xFFFF;   /* ignore buttons already held at boot */
    for (;;) {
        tick();
        uint16_t now = pad_read();
        uint16_t pressed = (uint16_t)(now & ~prev);
        prev = now;
        int stock = g_helper_expected && P->n_direct < 4 ? P->n_direct : -1;
        if (pressed & PAD_A) {
            if (!g_helper_expected) legacy_session(true, P->dial);
            else if (helper_call_again(1)) helper_main();
            else { sput(R_RESULT, C_RED, "  NO HELPER ANSWERED ON " SB_HELPER_CODE); show_menu(); }
        }
        else if (pressed & PAD_B) legacy_session(false, P->wait);
        else if (pressed & PAD_R) {
            bool sat = to_satiator();
            show_menu();
            sput(R_RESULT, C_RED, sat ? "  THE SATIATOR MENU DID NOT LOAD" : "  NO SATIATOR ANSWERED");
        }
        else if (pressed & PAD_START) launch(true, P->dial, 1, "NO CALL", false, false, false);   /* launch test */
        else if (stock >= 0 && (pressed & k_direct_btn[stock])) legacy_session(true, P->dial);
        else for (int i = 0; i < P->n_direct; i++)
            if (pressed & k_direct_btn[i]) { legacy_session(true, P->direct[i]); break; }
        if (pressed) { prev = 0xFFFF; sput(R_STATUS, C_GREY, "  CHOOSE A ROLE"); }
        wait_frames(1);
    }
}

/* ---- the switchboard on an AT*NL daemon: name, game, one call across disc changes ---- */

enum { H_STATUS = 12, H_RESULT = 13 };

static const struct { uint32_t id; const char* title; } k_titles[] = {
    { 0xA007FED9u, "DIE HARD ARCADE" },
    { 0x299ABC16u, "LAST BRONX" },
    { 0xACDC7656u, "TOUGE KING" },
    { 0xF9E58058u, "HERC'S ADVENTURES" },
    { 0x3FF25F22u, "WINTER HEAT" },
    { 0x15899F14u, "KERIOTOSSE" },
};

/* Titles of peers' discs, from the helper (TITLE?). */
static struct { uint32_t id; char title[25]; } g_peer_titles[8];
static int g_npeer_titles;
static sb_games_t g_games;       /* the helper's games folder */
static bool       g_games_want;  /* fetch it again: never fetched, or fetched while the helper was reading */

static const char* games_title(uint32_t id)
{
    for (int i = 0; i < g_games.n; i++)
        if (g_games.game[i].id == id && g_games.game[i].title[0]) return g_games.game[i].title;
    return 0;
}

static void ltitle(line_t* l, uint32_t id)
{
    for (unsigned i = 0; i < sizeof(k_titles) / sizeof(k_titles[0]); i++)
        if (k_titles[i].id == id) { ls(l, k_titles[i].title); return; }
    if (id == P->match_id) { lsn(l, P->title, 31); return; }
    const char* t = games_title(id);
    if (t) { ls(l, t); return; }
    for (int i = 0; i < g_npeer_titles; i++)
        if (g_peer_titles[i].id == id && g_peer_titles[i].title[0]) { ls(l, g_peer_titles[i].title); return; }
    ls(l, "GAME "); lx(l, id, 8);
}

/* "#10*0*0*22#" reads as 10.0.0.22; anything else as dialled. */
static void lnumber(line_t* l, const char* n)
{
    int len = (int)strnlen(n, 23), stars = 0;
    bool ip = len > 2 && n[0] == '#' && n[len - 1] == '#';
    for (int i = 1; ip && i < len - 1; i++) {
        if (n[i] == '*') stars++;
        else if (n[i] < '0' || n[i] > '9') ip = false;
    }
    if (!ip || stars != 3) { lsn(l, n, 23); return; }
    for (int i = 1; i < len - 1; i++) lc(l, n[i] == '*' ? '.' : n[i]);
}

static void clear_rows(int from, int to)
{
    for (int r = from; r <= to; r++) sput(r, C_WHITE, "");
}


static bool g_open;          /* library initialised and able to talk AT*NL */

static bool link_open(void)
{
    if (g_open) return true;
    saturn_io_config_t cfg = SATURN_IO_DEFAULTS;
    cfg.profile = SATURN_IO_PROFILE_XBAND;
    cfg.on_frame = on_frame;
    cfg.mode = SATURN_IO_MODE_ANSWER;
    cfg.advanced.use_irq = false;
    if (saturn_io_init(&cfg) != SATURN_IO_OK) return false;
    if (saturn_io_open() != SATURN_IO_OK) { saturn_io_release(); return false; }
    g_open = true;
    return true;
}

static void link_close(void)
{
    if (g_open) saturn_io_release();
    g_open = false;
}

/* Presses since the last call; *prev == 0xFFFF drops them and ignores buttons still held. */
static uint16_t pad_pressed(uint16_t* prev)
{
    if (*prev == 0xFFFF) { g_pad_edges = 0; g_pad_prev = 0xFFFF; *prev = 0; }
    uint16_t p = g_pad_edges;
    g_pad_edges = 0;
    return p;
}

static void set_result(const char* a, const char* b)
{
    line_t l = { .n = 0 };
    ls(&l, a); if (b) ls(&l, b);
    memcpy(g_result, l.b, (size_t)l.n);
    g_result[l.n] = '\0';
}

/* ---- the helper's control channel (sbc.h) ---- */

static bool     g_helper;        /* a call to the helper is up and answered HELLO */
static char     g_note[COLS + 1]; /* shown where the result goes when there is none */
static bool     g_helper_lost;   /* we had one: redial it from the menu, backing off */
static uint32_t g_helper_retry, g_helper_backoff;

/* This disc's title as players see it: the short one when we know it. */
static const char* my_title(void)
{
    static char t[25];
    line_t l = { .n = 0 };
    ltitle(&l, P->match_id);
    int n = l.n < 24 ? l.n : 24;
    memcpy(t, l.b, (size_t)n);
    t[n] = '\0';
    return t;
}

static int8_t g_sat;            /* a Satiator answered (1), did not (-1), not asked yet (0) */

static uint32_t hello_caps(void)
{
    return SB_CAPS | PANEL_CAPS | (g_save_addr ? SB_CAP_SAVE : 0) | (g_sat > 0 ? SB_CAP_LOADS_DISCS : 0);
}

static bool helper_hello(void)
{
    char name[13];
    if (!sbc_hello_as(hello_caps(), 4, P->match_id, my_title(), name))
        return false;
    /* a helper that cannot load discs here (no MiSTer): a Satiator can, so say so in a second HELLO */
    if (!g_sat && !(sbc_helper_caps & SB_CAP_LAUNCH)) {
        g_sat = sat_present() ? 1 : -1;
        if (g_sat > 0 && !sbc_hello_as(hello_caps(), 4, P->match_id, my_title(), name)) return false;
    }
    memcpy(g_me, name, sizeof(name));
    if (!sbc_my_game(P->match_id, my_title())) set_result("THE HELPER DID NOT TAKE THE GAME", 0);
    if (g_save_addr && (sbc_helper_caps & SB_CAP_SAVE)) {
        int n = bupraw_find(bupraw_internal, g_save_name, g_save, BUPRAW_DIR + g_save_max);
        (void)sbc_save_put(g_save, n > 0 ? n : 0);   /* a broken one is shared as none */
    }
    g_helper = true;
    g_games_want = (sbc_helper_caps & SB_CAP_GAMES) != 0;
    g_note[0] = '\0';
    if (sbc_patch_was) {
        line_t l = { .n = 0 };
        ls(&l, "BACK FROM "); ltitle(&l, sbc_patch_was);
        memcpy(g_note, l.b, (size_t)l.n);
        g_note[l.n] = '\0';
    }
    return true;
}

static void helper_hang_up(void)
{
    nlc_escape();
    (void)nlc_cmd("ATH0", 0, 0);
    uint32_t end = g_frames + 3u * g_fps;
    while (before(end) && saturn_io_modem_dcd() == 1) { tick_quiet(); nlc_drain(); }
}

static uint32_t g_dial_fields;
static bool g_dial_vb;

static uint32_t dial_clock(void* u)
{
    (void)u;
    bool vb = (TVSTAT & 0x0008) != 0;
    if (vb && !g_dial_vb) g_dial_fields++;
    g_dial_vb = vb;
    return g_dial_fields * 1000u / g_fps;
}

/* Dial the helper's code; false leaves no call up and the library released. */
static bool helper_dial(void)
{
    saturn_io_config_t cfg = SATURN_IO_DEFAULTS;
    link_close();
    sput(H_STATUS, C_YELLOW, "  CALLING THE HELPER");
    present();
    cfg.profile = SATURN_IO_PROFILE_XBAND;
    cfg.on_frame = on_frame;
    cfg.mode = SATURN_IO_MODE_DIAL;
    cfg.dial_number = SB_HELPER_CODE;
    cfg.dial_timeout_secs = 30;
    cfg.advanced.use_irq = false;
    cfg.advanced.clock_ms = dial_clock;
    if (saturn_io_init(&cfg) != SATURN_IO_OK) return false;
    g_open = true;
    /* open first: connect() alone would power-cycle the modem through the SMPC */
    if (saturn_io_open() != SATURN_IO_OK) { link_close(); return false; }
    (void)nlc_modem_reset(0);
    uint32_t t0 = dial_clock(0);
    if (saturn_io_connect() != SATURN_IO_OK) {
        /* the modem's own wait for carrier (S7) ran out: nothing answered. A quick refusal is a "no". */
        if (dial_clock(0) - t0 >= 10000u) g_helper_expected = true;
        link_close();
        return false;
    }
    if (helper_hello()) return true;
    if (saturn_io_modem_dcd() == 1) helper_hang_up();
    link_close();
    return false;
}

/* Boot: re-attach to a helper call left up, or dial one. False: no helper, nothing changed
 * except a failed local call (a call left up that is not the helper's stays up). */
static bool helper_boot(void)
{
    if (!link_open()) return false;
    if (saturn_io_modem_dcd() == 1) {
        sput(H_STATUS, C_YELLOW, "  REJOINING THE HELPER");
        present();
        for (int i = 0; i < 2; i++) {
            sbc_reattach_marker();
            if (helper_hello()) return true;
            if (sbc_error == SB_E_CALL_ENDED) break;
        }
        if (saturn_io_modem_dcd() == 1) { g_helper_expected = true; return false; }   /* probe() may own it */
    }
    return helper_dial();
}

/* The helper's line may still hold the call a reset dropped: call again until it answers, B stops. */
static bool helper_call_again(int tries)
{
    for (int i = 0; i < tries && g_helper_expected; i++) {
        line_t l = { .n = 0 };
        ls(&l, "  NO ANSWER: CALLING AGAIN (B: STOP)");
        lput(H_STATUS, C_YELLOW, &l);
        present();
        g_pad_edges = 0;
        uint32_t end = g_frames + 3u * g_fps;
        while (before(end)) tick();
        if (g_pad_edges & PAD_B) break;
        g_helper_expected = false;
        if (helper_boot()) return true;
    }
    return false;
}

static void helper_leave(void)
{
    if (!g_helper) return;
    g_helper = false;
    sbc_bye(0);
    helper_hang_up();
    link_close();
}

/* Back to the Satiator menu; returns only if there is none, false: no Satiator answered. The helper ends the call on
 * BYE, so the menu's own call finds the line free. */
static bool to_satiator(void)
{
    if (g_helper) helper_leave();
    else if (g_open && saturn_io_modem_dcd() == 1) helper_hang_up();
    link_close();
    int r = satiator_return();
    return r != -1 && r != -3;
}

static bool set_name(const char* t)
{
    if (g_helper) return sbc_set_name(t);
    return link_open() && nlc_set_name(t);
}

/* ---- rename: saturn-app's keyboard widget, drawn one text per run (a scene holds 32 texts) ---- */

static void sstr(int col, int row, int pal, const char* s) { scene_text(col, row, pal, s, (int)strlen(s)); }
static void sline(int col, int row, int pal, const line_t* l) { scene_text(col, row, pal, l->b, l->n); }

static lobby_input_t pad_to_lobby(uint16_t p)
{
    static const uint16_t from[8] = { PAD_RIGHT, PAD_LEFT, PAD_DOWN, PAD_UP, PAD_START, PAD_A, PAD_B, PAD_C };
    lobby_input_t out = 0;
    for (int i = 0; i < 8; i++)
        if (p & from[i]) out |= (lobby_input_t)(1u << i);   /* saturn-smpc's bit order */
    return out;
}

/* What A does on cell (x, y), asked of the widget: a glyph, "DEL", "OK", or "" for a blank cell. */
static int kbd_label(const sapp_kbd_t* k, int x, int y, char out[4])
{
    sapp_kbd_t t = *k;
    t.committed = t.cancelled = false;
    t.buffer[0] = 'A';
    t.buffer[1] = '\0';
    t.length = 1;
    t.cap_chars = 2;
    t.cur_x = (uint8_t)x;
    t.cur_y = (uint8_t)y;
    sapp_kbd_input(&t, pad_to_lobby(PAD_A), 0);
    if (t.committed) { memcpy(out, "OK", 3); return 2; }
    if (t.length == 0) { memcpy(out, "DEL", 4); return 3; }
    out[0] = t.length == 2 ? t.buffer[1] : '\0';
    out[1] = '\0';
    return out[0] ? 1 : 0;
}

static void title_row(void) { sstr(2, 1, UI_CYAN, "SWITCHBOARD"); }

static void kbd_render(const sapp_kbd_t* k, const char* note, int note_pal)
{
    char buf[SAPP_KBD_BUF_CAP + 1];
    lobby_scene_clear(&g_scene, UI_BG);
    title_row();
    sstr(2, 3, UI_YELLOW, "YOUR NAME");
    memcpy(buf, k->buffer, k->length);
    buf[k->length] = k->length < k->cap_chars ? '_' : '\0';
    buf[k->length + 1] = '\0';
    sstr(k->origin_col, 5, UI_WHITE, buf);
    for (int y = 0; y < k->rows; y++) {
        char row[UI_COLS];
        int pos = 0, hs = -1, he = -1;
        memset(row, ' ', sizeof(row));
        for (int x = 0; x < k->cols; x++) {
            char lab[4];
            int n = kbd_label(k, x, y, lab), w = n + 2 > k->cell_w ? n + 2 : k->cell_w;
            if (pos + w > (int)sizeof(row)) break;
            memcpy(row + pos + 1, lab, (size_t)n);
            if (x == k->cur_x && y == k->cur_y) {
                row[pos] = '[';
                row[pos + 1 + (n ? n : 1)] = ']';
                hs = pos;
                he = pos + 2 + (n ? n : 1);
            }
            pos += w;
        }
        int r = k->origin_row + y * k->cell_h;
        if (hs < 0) { scene_text(k->origin_col, r, UI_WHITE, row, pos); continue; }
        if (hs) scene_text(k->origin_col, r, UI_WHITE, row, hs);
        scene_text(k->origin_col + hs, r, UI_YELLOW, row + hs, he - hs);
        if (pos > he) scene_text(k->origin_col + he, r, UI_WHITE, row + he, pos - he);
    }
    sstr(2, 23, note_pal, note);
    sstr(2, 26, UI_DIM, "A TYPE   B DELETE   PICK OK TO SAVE");
    g_dirty = true;
}

static void (*g_keepalive)(void);            /* polls the helper from screens with their own loop */

/* True when a new name was stored. can_back: B on an empty name leaves without one. */
static bool rename_screen(bool can_back)
{
    sapp_kbd_t k;
    sapp_kbd_layout_t lay = SAPP_KBD_LAYOUT_FULL(false);
    const char* note = can_back ? "B ON AN EMPTY NAME GOES BACK" : "CHOOSE A NAME FOR THE OTHERS";
    int note_pal = UI_DIM;
    uint16_t prev = 0xFFFF;
    bool own = g_scene_own, saved = false;

    lay.origin_row = 8;
    sapp_kbd_init(&k, g_me, lay);
    g_scene_own = true;
    for (;;) {
        kbd_render(&k, note, note_pal);
        uint16_t p = 0;
        while (!p) { tick(); p = pad_pressed(&prev); if (g_keepalive) g_keepalive(); wait_frames(1); }
        bool was_empty = k.length == 0;
        sapp_kbd_input(&k, pad_to_lobby(p), 0);
        if ((p & PAD_B) && was_empty && can_back) break;
        if (!k.committed) continue;
        k.committed = false;
        if (!set_name(k.buffer)) { note = "THE HELPER DID NOT TAKE IT"; note_pal = UI_RED; continue; }
        memcpy(g_me, k.buffer, (size_t)k.length + 1);
        saved = true;
        break;
    }
    g_scene_own = own;
    g_dirty = true;
    return saved;
}

static void edit_name(void) { (void)rename_screen(g_me[0] != '\0'); }

/* ---- the menu: every action is an item (d-pad moves, A selects, B backs out) ---- */

typedef enum { IT_HERE, IT_OTHER, IT_FIND, IT_CALL, IT_RENAME, IT_HANGUP } item_kind_t;
typedef struct { uint8_t kind, arg, row; } item_t;

static item_t       g_items[NLC_MAX_PEERS + 4];
static int          g_nitems;
static bool         g_attached, g_ready, g_have;
static nlc_status_t g_st;
static sb_state_t   g_hs;            /* the helper's last STATE */
static bool         g_hs_have;

static void item_add(int kind, int arg, int row)
{
    g_items[g_nitems++] = (item_t){ (uint8_t)kind, (uint8_t)arg, (uint8_t)row };
}

static void lpad(line_t* l, int col) { while (l->n < col) lc(l, ' '); }

static bool peer_here(const nlc_peer_t* p) { return p->state == 3 && p->game == P->match_id; }

static const char* peer_label(const nlc_peer_t* p) { return p->name[0] ? p->name : "PARTNER"; }

static void lpeer_where(line_t* l, const nlc_peer_t* p)
{
    if (p->state == 3) ltitle(l, p->game);
    else if (p->state == 2) ls(l, "CHOOSING A GAME");
    else if (p->state == 1 && p->game) { ls(l, "IN "); ltitle(l, p->game); }
    else if (p->state == 1) ls(l, "BUSY");
    else ls(l, "CONNECTING");
}

/* What the player should know or do next, for the status row. */
static void lnext(line_t* l)
{
    const nlc_peer_t* here = 0;
    for (int i = 0; g_have && i < g_st.npeers; i++)
        if (peer_here(&g_st.peer[i])) { here = &g_st.peer[i]; break; }
    if (!g_attached) { ls(l, "FIND A PLAYER OR CALL AN ADDRESS"); return; }
    if (!here && g_st.npeers && g_st.peer[0].state == 3) { ls(l, "SWAP DISCS TO PLAY TOGETHER"); return; }
    if (!here) { ls(l, "WAITING FOR A PLAYER IN THIS GAME"); return; }
    if (g_ready && here->ready) { ls(l, "BOTH READY: STARTING"); return; }
    if (g_ready) { ls(l, "READY. WAITING FOR "); ls(l, peer_label(here)); return; }
    ls(l, "SELECT "); ls(l, peer_label(here)); ls(l, " TO START");
}

static void show_menu_screen(int sel)
{
    line_t l = { .n = 0 };
    int r = 0;

    clear_rows(0, ROWS - 1);
    g_nitems = 0;
    ls(&l, "SWITCHBOARD");
    line_t t = { .n = 0 };
    ltitle(&t, P->match_id);
    lpad(&l, COLS - t.n > 21 ? COLS - t.n : 21);
    lsn(&l, t.b, t.n);
    lput(r++, C_CYAN, &l);

    l.n = 0;
    ls(&l, "PLAYER  "); ls(&l, g_me[0] ? g_me : "(NO NAME)");
    if (g_ready) { lpad(&l, 30); ls(&l, "READY"); }
    else if (g_helper) { lpad(&l, 30); ls(&l, "HELPER"); }
    lput(r++, g_ready ? C_GREEN : C_WHITE, &l);
    r++;

    sput(r++, C_GREY, "PLAYERS IN THIS GAME");
    int here = 0;
    for (int i = 0; g_have && i < g_st.npeers; i++) {
        const nlc_peer_t* p = &g_st.peer[i];
        if (!peer_here(p)) continue;
        l.n = 0;
        ls(&l, "  "); ls(&l, peer_label(p)); lpad(&l, 18); ls(&l, p->ready ? "READY" : "NOT READY");
        item_add(IT_HERE, i, r);
        lput(r++, p->ready ? C_GREEN : C_WHITE, &l);
        here++;
    }
    if (!here) sput(r++, C_GREY, g_attached ? "  NOBODY YET" : "  NOT CONNECTED");
    r++;

    sput(r++, C_GREY, "OTHER PLAYERS");
    for (int i = 0; g_have && i < g_st.npeers; i++) {
        const nlc_peer_t* p = &g_st.peer[i];
        if (peer_here(p)) continue;
        l.n = 0;
        ls(&l, "  "); ls(&l, peer_label(p)); lpad(&l, 18); lpeer_where(&l, p);
        item_add(IT_OTHER, i, r);
        lput(r++, C_WHITE, &l);
    }
    uint16_t c_call = g_attached ? C_GREY : C_WHITE;
    item_add(IT_FIND, 0, r);   sput(r++, c_call, "  FIND A PLAYER");
    item_add(IT_CALL, 0, r);   sput(r++, c_call, "  CALL AN ADDRESS");
    item_add(IT_RENAME, 0, r); sput(r++, C_WHITE, "  RENAME");
    if (g_attached) { item_add(IT_HANGUP, 0, r); sput(r++, C_WHITE, "  HANG UP"); }

    if (sel >= 0 && sel < g_nitems) {
        g_text[g_items[sel].row][0] = '>';
        g_color[g_items[sel].row] = C_YELLOW;
    }
    l.n = 0;
    ls(&l, "  "); lnext(&l);
    lput(H_STATUS, g_ready ? C_GREEN : C_YELLOW, &l);
    if (g_result[0]) sput(H_RESULT, C_RED, g_result);
    else sput(H_RESULT, C_GREY, "UP/DOWN  MOVE    A  SELECT");
}

static bool helper_peers(void) { return g_helper && (sbc_helper_caps & SB_CAP_PEERS); }

/* Ask the helper for the title of any peer disc we cannot name yet. */
static void learn_titles(void)
{
    for (int i = 0; i < g_hs.n; i++) {
        uint32_t id = g_hs.peer[i].game;
        bool known = !id || id == P->match_id || games_title(id);
        for (unsigned k = 0; !known && k < sizeof(k_titles) / sizeof(k_titles[0]); k++) known = k_titles[k].id == id;
        for (int k = 0; !known && k < g_npeer_titles; k++) known = g_peer_titles[k].id == id;
        if (known) continue;
        int slot = g_npeer_titles < 8 ? g_npeer_titles++ : (int)(id % 8);
        g_peer_titles[slot].id = id;
        (void)sbc_title(id, g_peer_titles[slot].title);
    }
}

/* A list under a title; returns the chosen index, or -1 for B or the BACK item. */
static int submenu(const char* title, const char* const* labels, int n, const char* note)
{
    int sel = 0;
    uint16_t prev = 0xFFFF;
    for (;;) {
        clear_rows(0, ROWS - 1);
        sput(0, C_CYAN, title);
        for (int i = 0; i <= n; i++) {
            line_t l = { .n = 0 };
            ls(&l, i == sel ? "> " : "  "); ls(&l, i < n ? labels[i] : "BACK");
            lput(2 + i, i == sel ? C_YELLOW : C_WHITE, &l);
        }
        if (note) sput(H_STATUS, C_GREY, note);
        sput(H_RESULT, C_GREY, "UP/DOWN  MOVE    A  SELECT    B  BACK");
        present();
        uint16_t p = 0;
        while (!p) { tick(); p = pad_pressed(&prev); wait_frames(1); }
        if (p & PAD_UP) sel = (sel + n) % (n + 1);
        if (p & PAD_DOWN) sel = (sel + 1) % (n + 1);
        if (p & PAD_B) return -1;
        if (p & PAD_A) return sel < n ? sel : -1;
    }
}

/* ---- connected: a held call (contract flow C) ---- */

static void attach(void)
{
    g_attached = true;
    g_ready = false;
    g_have = false;
    if (!nlc_report_game(P->match_id)) set_result("THE MODEM DID NOT TAKE THE GAME", 0);
}

static void call_over(const char* why)
{
    g_attached = g_ready = g_have = false;
    set_result(why, 0);
}

static void hang_up(void)
{
    sput(H_STATUS, C_YELLOW, "  HANGING UP");
    present();
    (void)nlc_cmd("ATH0", 0, 0);
    uint32_t end = g_frames + 3u * g_fps;
    while (before(end) && saturn_io_modem_dcd() == 1) { tick(); nlc_drain(); }
    call_over("YOU HUNG UP");
}

/* Returns only if the game did not start; the caller re-attaches. */
static void start_game(const char* partner)
{
    line_t l = { .n = 0 };
    ls(&l, "  STARTING "); ltitle(&l, P->match_id);
    lput(H_STATUS, C_CYAN, &l);
    present();
    if (nlc_cmd("ATO", 0, 0) != NLC_CONNECT) { set_result("COULD NOT START: NO CONNECT", 0); return; }
    if (saturn_io_get_state() != SATURN_IO_STATE_CONNECTED) saturn_io_online();

    bool master = false;
    uint32_t seed = make_seed();
    char name[13];
    memcpy(name, partner, 13);
    agree_t a = agree(&master, true, &seed, name, 0);
    if (a == AGREE_OK) launch(master, master ? P->dial : P->wait, seed, name, true, false, false);
    set_result("COULD NOT START: ", a == AGREE_OK ? "HANDOVER FAILED" : agree_name(a));
}

/* Poll the daemon; false when the call is over. */
static bool poll_daemon(int* misses)
{
    nlc_status_t st;
    if (saturn_io_modem_dcd() == 0) { call_over("THE CALL ENDED"); return false; }
    if (!nlc_status(&st)) {
        if (nlc_saw_no_carrier || ++*misses >= 5) { call_over("THE CALL ENDED"); return false; }
        return true;
    }
    *misses = 0;
    if (st.link == 0) { call_over("THE CALL ENDED"); return false; }
    g_st = st;
    g_have = true;
    if (g_ready && st.match != 0 && st.match == P->match_id) {
        char partner[13] = "PARTNER";
        for (int i = 0; i < st.npeers; i++)
            if (peer_here(&st.peer[i])) { memcpy(partner, peer_label(&st.peer[i]), 13); break; }
        start_game(partner);
        if (saturn_io_modem_dcd() == 0) { call_over("THE CALL ENDED"); return false; }
        nlc_escape();
        attach();
    }
    return true;
}

static void helper_retry_later(void)
{
    g_helper_lost = true;
    g_helper_backoff = g_helper_backoff ? (g_helper_backoff * 2 > 60 ? 60 : g_helper_backoff * 2) : 5;
    g_helper_retry = g_frames + g_helper_backoff * g_fps;
}

static void helper_redial(void)
{
    link_close();
    if (helper_boot()) {
        g_helper_lost = false;
        g_helper_backoff = 0;
        g_result[0] = '\0';
        return;
    }
    set_result("THE HELPER CALL ENDED", 0);
    helper_retry_later();
}

/* Both players chose this game: GO, then today's agreement end to end over the relay, then the game.
 * Returns only if it did not start, with the helper call back in control mode. */
static void helper_start(const sb_start_t* s)
{
    line_t l = { .n = 0 };
    bool own = g_scene_own;
    g_scene_own = false;
    clear_rows(0, ROWS - 1);
    sput(0, C_CYAN, "  SWITCHBOARD");
    ls(&l, "  STARTING "); ltitle(&l, P->match_id);
    lput(2, C_WHITE, &l);
    l.n = 0;
    ls(&l, "  WITH "); ls(&l, s->name[0] ? s->name : "PLAYER");
    lput(3, C_WHITE, &l);
    sput(H_STATUS, C_CYAN, "  CONNECTING");
    present();
    const char* why = 0;
    g_save_len = -1;
    if (s->game == P->match_id && s->master == SB_LOCKSTEP && g_save_addr && (sbc_helper_caps & SB_CAP_SAVE))
        g_save_len = sbc_save_get(g_save, BUPRAW_DIR + g_save_max);
    if (s->game != P->match_id) why = "OTHER GAME";
    else if (!sbc_go(s->idx, s->game)) why = sbc_error == SB_E_NO_MATCH ? "IT WAS CANCELLED" : "NO ANSWER";
    else if (s->master == SB_LOCKSTEP) {
        /* the game feeds every console the helper's pads itself: no peer to agree with, the seed holds the seats */
        if (saturn_io_get_state() != SATURN_IO_STATE_CONNECTED) saturn_io_online();
        g_session_seed = s->seed2;
        launch(false, SB_HELPER_CODE, s->seed, s->name, true, true, true);
        why = "HANDOVER FAILED";
    } else {
        if (saturn_io_get_state() != SATURN_IO_STATE_CONNECTED) saturn_io_online();
        bool master = s->master != 0;
        uint32_t seed = s->seed;
        char name[13];
        memcpy(name, s->name, sizeof(name));
        agree_t a = agree(&master, false, &seed, name, 0);
        /* the game's own redial (carrier loss) must reach the helper, never the matchmaker */
        if (a == AGREE_OK) launch(master, SB_HELPER_CODE, seed, name, true, true, false);
        why = a == AGREE_OK ? "HANDOVER FAILED" : agree_name(a);
    }
    char msg[COLS + 1];
    set_result("COULD NOT START: ", why);
    memcpy(msg, g_result, sizeof(msg));
    g_helper = false;
    helper_redial();
    if (g_helper) memcpy(g_result, msg, sizeof(msg));
    g_scene_own = own;
    g_dirty = true;
}

static void poll_helper(void)
{
    sb_start_t start;
    uint8_t next;
    int r = sbc_poll(&g_hs, &start, 0, true, &next);
    if (r == 2) { helper_start(&start); return; }
    if (r == 1) {
        g_hs_have = true;
        learn_titles();
        return;
    }
    g_hs_have = false;
    g_helper = false;
    helper_redial();
}

/* ---- not connected (contract flow A) ---- */

static void connect_to(bool master, const char* number)
{
    char peer_name_buf[13] = "PEER";
    uint32_t seed;
    bool menu = true;

    g_result[0] = '\0';
    if (g_helper) {             /* no peers through the helper yet: leave its call, then today's session */
        helper_leave();
        legacy_session(master, number);
        char why[sizeof(g_result)];
        memcpy(why, g_result, sizeof(why));
        helper_redial();
        if (g_helper) memcpy(g_result, why, sizeof(why));
        return;
    }
    if (link_open()) (void)nlc_report_game(P->match_id);
    link_close();
    agree_t a = session(master, number, &seed, peer_name_buf, &menu);
    if (a == AGREE_NO_CALL) return;
    if (a == AGREE_OK && !menu) { launch(master, number, seed, peer_name_buf, true, false, false); return; }
    if (a == AGREE_OK || a == AGREE_OTHER_GAME) {
        nlc_status_t st;
        g_open = true;
        nlc_escape();
        for (int i = 0; i < 4; i++) {
            if (nlc_status(&st) && st.held) { g_result[0] = '\0'; attach(); return; }
            uint32_t end = g_frames + g_fps * 3u / 4u;
            while (before(end)) { tick_quiet(); nlc_drain(); }
        }
    }
    if (a == AGREE_CALL_ENDED) fail("NO CALL: ", "NO CARRIER");
    else fail("NO AGREEMENT: ", agree_name(a));
    saturn_io_disconnect();
    saturn_io_shutdown();
    g_open = false;
}

static void find_menu(void)
{
    static const char* const labels[2] = { "JOIN A WAITING PLAYER", "WAIT FOR A PLAYER" };
    int c = submenu("FIND A PLAYER", labels, 2, 0);
    if (c == 0) connect_to(true, P->dial);
    else if (c == 1) connect_to(false, P->wait);
}

static void call_menu(void)
{
    static char text[4][COLS];
    const char* labels[4];
    for (int i = 0; i < P->n_direct && i < 4; i++) {
        line_t l = { .n = 0 };
        ls(&l, "CALL "); lnumber(&l, P->direct[i]);
        memcpy(text[i], l.b, (size_t)l.n);
        text[i][l.n < COLS ? l.n : COLS - 1] = '\0';
        labels[i] = text[i];
    }
    int n = P->n_direct < 4 ? P->n_direct : 4;
    int c = submenu("CALL AN ADDRESS", labels, n, n ? 0 : "  NO ADDRESSES ON THIS DISC");
    if (c < 0) return;
    connect_to(true, P->direct[c]);
}

static void select_item(const item_t* it)
{
    g_result[0] = '\0';
    switch (it->kind) {
    case IT_HERE:
        if (!g_attached) break;
        if (!g_ready) {
            g_ready = nlc_set_ready(true);
            if (!g_ready) set_result("THE MODEM DID NOT TAKE READY", 0);
        } else {
            (void)nlc_set_ready(false);
            g_ready = false;
        }
        break;
    case IT_OTHER:
        if (g_st.peer[it->arg].state == 3) set_result("SWAP TO THEIR GAME TO PLAY TOGETHER", 0);
        else set_result("THEY ARE NOT IN THE SWITCHBOARD YET", 0);
        break;
    case IT_FIND:
    case IT_CALL:
        if (g_attached) { set_result("HANG UP FIRST", 0); break; }
        if (it->kind == IT_FIND) find_menu(); else call_menu();
        break;
    case IT_RENAME:
        edit_name();
        break;
    case IT_HANGUP:
        if (g_attached) hang_up();
        break;
    }
}

static int here_count(void)
{
    int n = 0;
    for (int i = 0; g_have && i < g_st.npeers; i++) n += peer_here(&g_st.peer[i]);
    return n;
}

static void __attribute__((noreturn)) switchboard(void)
{
    int sel = 0, misses = 0, had_here = 0;
    item_t cur = { IT_FIND, 0, 0 };
    uint32_t next_poll = g_frames;
    uint16_t prev = 0xFFFF;

    if (!g_me[0]) edit_name();
    for (;;) {
        show_menu_screen(-1);
        int here = here_count();
        sel = 0;
        for (int i = 0; i < g_nitems; i++)
            if ((here > had_here && g_items[i].kind == IT_HERE) ||
                (here <= had_here && g_items[i].kind == cur.kind && g_items[i].arg == cur.arg)) { sel = i; break; }
        had_here = here;
        cur = g_items[sel];
        show_menu_screen(sel);
        tick();
        uint16_t p = pad_pressed(&prev);
        if (p & PAD_UP) sel = (sel + g_nitems - 1) % g_nitems;
        if (p & PAD_DOWN) sel = (sel + 1) % g_nitems;
        cur = g_items[sel];
        if (p & PAD_A) {
            select_item(&cur);
            if (cur.kind != IT_HERE) prev = 0xFFFF;
            next_poll = g_frames;
            misses = 0;
        }
        if (g_attached && !before(next_poll)) {
            next_poll = g_frames + g_fps * 3u / 4u;
            (void)poll_daemon(&misses);
        } else if (g_helper && !before(next_poll)) {
            next_poll = g_frames + g_fps / 2u;
            poll_helper();
        } else if (g_helper_lost && !g_attached && !before(g_helper_retry)) {
            helper_redial();
        }
        wait_frames(1);
    }
}

/* ---- the switchboard on a helper with peer links: saturn-app scene, d-pad + A/B ---- */

enum { V_MAIN, V_PLAYER, V_HANGUP, V_CALL };
enum { HI_HERE, HI_OTHER, HI_FIND, HI_CALL, HI_RENAME, HI_HANGUP, HI_DROP, HI_DIAL, HI_BACK, HI_GAME,
       HI_ASK, HI_ACCEPT, HI_DECLINE, HI_UNASK, HI_ONLINE, HI_CANCEL };

typedef struct { uint8_t kind, arg; } hitem_t;

#define H_MAX_GAMES (SB_MAX_GAMES + SB_MAX_PEERS)

static hitem_t    h_items[SB_MAX_PEERS + H_MAX_GAMES + 6];
static uint32_t   h_game[H_MAX_GAMES];       /* the GAMES rows: the helper's folder (or the known titles), then peers' */
static int        h_ngame, h_gtop;
static uint32_t   g_pick;                    /* the disc we picked and must put in ourselves (0: none) */
static int        h_n, h_view, h_at;          /* h_at: the selection's position, for when it goes away */
static hitem_t    h_cur, h_main_cur;         /* the selection, kept by identity across redraws */
static uint8_t    h_peer;                    /* the player V_PLAYER shows */
static char       h_event[COLS + 1];         /* the last thing that happened, shown for a few seconds */
static int        h_event_pal;
static uint32_t   h_event_until;
static const char* h_busy;                   /* a blocking step in progress */
static sb_state_t h_prev;
static bool       h_prev_have;
static uint8_t    h_page;                    /* the STATE page the next POLL asks for */
static bool       h_touched;                 /* a button since the last POLL: the helper's idle timer */
static int        h_ptop;                    /* first player row shown */
static uint32_t   h_pending, h_pending_until; /* a start agreed before this disc booted: wait for its START */
static char       h_pending_name[13];
static uint32_t   h_my_want;                 /* the game we picked with the partner: its echo is not their pick */

static bool lobby(void) { return (sbc_helper_caps & SB_CAP_LOBBY) != 0; }

static const char* pname(const sb_peer_t* p) { return p->name[0] ? p->name : "PLAYER"; }
static bool here(const sb_peer_t* p) { return p->where == SB_W_MENU && p->game == P->match_id; }
static bool on_game(const sb_peer_t* p) { return (p->where == SB_W_MENU || p->where == SB_W_SWITCHING) && p->game; }

static void h_game_add(uint32_t id)
{
    for (int i = 0; i < h_ngame; i++) if (h_game[i] == id) return;
    if (id && h_ngame < H_MAX_GAMES) h_game[h_ngame++] = id;
}

static const sb_peer_t* h_find_peer(const sb_state_t* st, uint8_t idx);

static void h_games_build(void)
{
    h_ngame = 0;
    if (lobby() && g_hs_have && h_find_peer(&g_hs, g_hs.partner) && g_games.n) {
        for (int i = 0; i < g_games.n; i++) h_game_add(g_games.game[i].id);
        return;
    }
    for (int i = 0; i < g_games.n; i++) h_game_add(g_games.game[i].id);
    if (!g_games.n)
        for (unsigned i = 0; i < sizeof(k_titles) / sizeof(k_titles[0]); i++) h_game_add(k_titles[i].id);
    h_game_add(P->match_id);
    for (int i = 0; g_hs_have && i < g_hs.n; i++)
        if (on_game(&g_hs.peer[i])) h_game_add(g_hs.peer[i].game);
}

static const sb_peer_t* h_find_peer(const sb_state_t* st, uint8_t idx)
{
    for (int i = 0; idx && i < st->n; i++)
        if (st->peer[i].idx == idx) return &st->peer[i];
    return 0;
}

static void h_say_for(const char* a, const char* b, int pal, uint32_t secs)
{
    line_t l = { .n = 0 };
    ls(&l, a);
    if (b) ls(&l, b);
    if (l.n > 36) l.n = 36;
    memcpy(h_event, l.b, (size_t)l.n);
    h_event[l.n] = '\0';
    h_event_pal = pal;
    h_event_until = g_frames + secs * g_fps;
}

static void h_say(const char* a, const char* b, int pal) { h_say_for(a, b, pal, 6); }

static bool h_is(int kind, int arg) { return h_cur.kind == kind && h_cur.arg == arg; }
static int  h_pal(int kind, int arg, int pal) { return h_is(kind, arg) ? UI_YELLOW : pal; }

static void h_mark(int kind, int arg, int row)
{
    if (h_n < (int)(sizeof(h_items) / sizeof(h_items[0]))) h_items[h_n++] = (hitem_t){ (uint8_t)kind, (uint8_t)arg };
    if (h_is(kind, arg)) sstr(2, row, UI_YELLOW, ">");
}

static void h_action(int kind, int arg, int row, const char* label)
{
    h_mark(kind, arg, row);
    sstr(4, row, h_pal(kind, arg, UI_WHITE), label);
}

/* Where a player is, as the OTHER PLAYERS column shows it; returns its colour. */
static int lwhere(line_t* l, const sb_peer_t* p)
{
    switch (p->where) {
    case SB_W_CONNECTING: ls(l, "JOINING"); return UI_DIM;
    case SB_W_MENU:       if (p->game) ltitle(l, p->game); else ls(l, "IN MENU"); return UI_WHITE;
    case SB_W_WITH_ME:    ls(l, "PLAYING WITH YOU"); return UI_GREEN;
    case SB_W_WITH_OTHER: ls(l, "PLAYING "); if (p->game) ltitle(l, p->game); return UI_DIM;
    case SB_W_AWAY:       ls(l, "OFF"); return UI_DIM;
    case SB_W_SWITCHING:  ls(l, "PICKED "); ltitle(l, p->game); return UI_GREEN;
    case SB_W_LOADING:    ls(l, "LOADING "); ltitle(l, p->game); return UI_CYAN;
    case SB_W_IDLE:       ls(l, "IDLE"); return UI_DIM;
    case SB_W_LOST:       ls(l, "CONNECTION LOST"); return UI_RED;
    default:              ls(l, "HUNG UP"); return UI_DIM;
    }
}

/* The status line: what to do or what is being waited for. */
static int h_next(line_t* l)
{
    const sb_state_t* st = &g_hs;
    const sb_peer_t *mine = 0, *asks = 0, *picked = 0;
    int nhere = 0;
    if (h_busy) { ls(l, h_busy); return UI_CYAN; }
    if (!g_helper) { ls(l, "HELPER LOST. TRYING AGAIN"); return UI_RED; }
    for (int i = 0; g_hs_have && i < st->n; i++) {
        const sb_peer_t* p = &st->peer[i];
        if (p->i_ready && !mine) mine = p;
        if (here(p) && p->they_ready && !asks) asks = p;
        if (p->where == SB_W_SWITCHING && !picked) picked = p;
        nhere += here(p);
    }
    if (mine && mine->they_ready) { ls(l, "STARTING WITH "); ls(l, pname(mine)); return UI_GREEN; }
    if (mine) { ls(l, "WAITING FOR "); ls(l, pname(mine)); return UI_GREEN; }
    if (asks) { ls(l, pname(asks)); ls(l, " IS READY. PICK THEM"); return UI_GREEN; }
    if (g_pick && g_pick != P->match_id) { ls(l, "PUT IN "); ltitle(l, g_pick); return UI_CYAN; }
    if (picked && picked->game == P->match_id) { ls(l, pname(picked)); ls(l, " IS COMING HERE"); return UI_GREEN; }
    if (picked) { ls(l, pname(picked)); ls(l, " PICKED "); ltitle(l, picked->game); return UI_GREEN; }
    if (st->flags & SB_F_FINDING) { ls(l, "LOOKING FOR PLAYERS..."); return UI_YELLOW; }
    if (nhere) { ls(l, "PICK A PLAYER TO PLAY"); return UI_WHITE; }
    if (g_hs_have && st->n) { ls(l, "PICK THEIR GAME TO PLAY TOGETHER"); return UI_WHITE; }
    ls(l, "FIND PLAYERS, THEN PICK A GAME");
    return UI_WHITE;
}

/* One text per row (a scene holds 32): the marker, the label, and its columns. */
static void h_row(int kind, int arg, int row, int pal, const line_t* cols)
{
    line_t l = { .n = 0 };
    bool sel = h_is(kind, arg);
    if (h_n < (int)(sizeof(h_items) / sizeof(h_items[0]))) h_items[h_n++] = (hitem_t){ (uint8_t)kind, (uint8_t)arg };
    if (row < 0) return;
    ls(&l, sel ? "> " : "  ");
    lsn(&l, cols->b, cols->n);
    if (l.n > 38) l.n = 38;
    sline(2, row, sel ? UI_YELLOW : pal, &l);
}

/* Who is on game id, for its GAMES row. */
static void lplayers_on(line_t* l, uint32_t id)
{
    int n = 0;
    if (id == P->match_id) { ls(l, "YOU"); n++; }
    for (int i = 0; g_hs_have && i < g_hs.n; i++) {
        const sb_peer_t* p = &g_hs.peer[i];
        if (!on_game(p) || p->game != id) continue;
        if (n++ < 2) { if (n > 1) ls(l, " "); ls(l, pname(p)); }
    }
    if (n > 2) { ls(l, " +"); lc(l, (char)('0' + (n - 2 > 9 ? 9 : n - 2))); }
}

static void h_action_at(int kind, int col, int row, const char* label)
{
    line_t l = { .n = 0 };
    if (h_n < (int)(sizeof(h_items) / sizeof(h_items[0]))) h_items[h_n++] = (hitem_t){ (uint8_t)kind, 0 };
    ls(&l, h_is(kind, 0) ? ">" : " ");
    ls(&l, label);
    sline(col, row, h_is(kind, 0) ? UI_YELLOW : UI_WHITE, &l);
}

/* Players first (with what they are on), then the games to pick, then the actions on one row. */
static void h_render_main(void)
{
    line_t l = { .n = 0 };
    int r = 3, n = g_hs_have ? g_hs.n : 0, nhere = 0, linked = 0;

    ls(&l, "YOU  "); ls(&l, g_me[0] ? g_me : "NO NAME"); lpad(&l, 18); ltitle(&l, P->match_id);
    if (l.n > 38) l.n = 38;
    sline(2, r, UI_WHITE, &l);
    r += 2;
    for (int i = 0; i < n; i++) {
        nhere += here(&g_hs.peer[i]);
        linked += g_hs.peer[i].where != SB_W_GONE;
    }
    sstr(2, r++, UI_YELLOW, nhere ? "PLAYERS             THEM    YOU" : "PLAYERS");
    for (int i = 0; i < n; i++) {
        const sb_peer_t* p = &g_hs.peer[i];
        int pal = UI_WHITE;
        l.n = 0;
        ls(&l, pname(p));
        if (here(p)) {
            lpad(&l, 18); ls(&l, p->they_ready ? "READY" : "-");
            lpad(&l, 26); ls(&l, p->i_ready ? "READY" : "-");
            if (p->they_ready || p->i_ready) pal = UI_GREEN;
            h_row(HI_HERE, p->idx, r++, pal, &l);
            continue;
        }
        lpad(&l, 14);
        pal = lwhere(&l, p);
        if (p->where == SB_W_MENU) pal = UI_WHITE;
        h_row(HI_OTHER, p->idx, r++, pal, &l);
    }
    if (!n) sstr(4, r++, UI_DIM, "NOBODY YET");
    r++;

    h_games_build();
    int first = r + 1, rows = 20 - first, at = -1;
    for (int i = 0; i < h_ngame; i++) if (h_is(HI_GAME, i)) at = i;
    if (rows < 1) rows = 1;
    if (at >= 0 && at < h_gtop) h_gtop = at;
    if (at >= h_gtop + rows) h_gtop = at - rows + 1;
    if (h_gtop > h_ngame - rows) h_gtop = h_ngame - rows > 0 ? h_ngame - rows : 0;
    l.n = 0;
    ls(&l, "GAMES");
    if (h_ngame > rows) { ls(&l, " "); lc(&l, (char)('0' + (h_gtop + 1) / 10)); lc(&l, (char)('0' + (h_gtop + 1) % 10));
                          ls(&l, "-"); int e = h_gtop + rows; lc(&l, (char)('0' + e / 10)); lc(&l, (char)('0' + e % 10)); }
    if (g_games.flags & SB_F_GAMES_BUSY) ls(&l, " (READING)");
    lpad(&l, 20); ls(&l, "ON IT");
    sline(2, r, UI_YELLOW, &l);
    for (int i = 0; i < h_ngame; i++) {
        bool shown = i >= h_gtop && i < h_gtop + rows;
        uint32_t id = h_game[i];
        l.n = 0;
        ltitle(&l, id);
        if (l.n > 17) l.n = 17;
        lpad(&l, 18);
        int before_n = l.n;
        lplayers_on(&l, id);
        int pal = id == P->match_id ? UI_CYAN : l.n > before_n ? UI_GREEN : UI_WHITE;
        if (id == g_pick && id != P->match_id) { l.n = before_n; ls(&l, "PUT IT IN"); pal = UI_CYAN; }
        h_row(HI_GAME, i, shown ? first + i - h_gtop : -1, pal, &l);
    }
    h_action_at(HI_FIND, 2, 21, g_hs.flags & SB_F_FINDING ? "STOP LOOKING" : "FIND PLAYERS");
    if (P->n_direct) h_action_at(HI_CALL, 16, 21, "CALL");
    h_action_at(HI_RENAME, 22, 21, "RENAME");
    if (linked) h_action_at(HI_HANGUP, 30, 21, "HANG UP");
}

static void h_render_player(void)
{
    const sb_peer_t* p = g_hs_have ? h_find_peer(&g_hs, h_peer) : 0;
    line_t l = { .n = 0 };
    if (!p) { sstr(2, 3, UI_DIM, "NOT CONNECTED NOW"); h_action(HI_BACK, 0, 6, "BACK"); return; }
    sstr(2, 3, UI_YELLOW, pname(p));
    if (p->where == SB_W_MENU && p->game) ls(&l, "ON ");
    int pal = lwhere(&l, p);
    sline(2, 4, pal, &l);
    if (p->where < SB_W_GONE) h_action(HI_DROP, p->idx, 6, "HANG UP");
    h_action(HI_BACK, 0, 7, "BACK");
    l.n = 0;
    if (p->where == SB_W_MENU && p->game && p->game != P->match_id) { ls(&l, "SWAP TO "); ltitle(&l, p->game); ls(&l, " TO PLAY"); }
    else if (p->where == SB_W_WITH_OTHER || p->where == SB_W_AWAY) ls(&l, "THEY ARE NOT IN THE SWITCHBOARD");
    if (l.n > 36) l.n = 36;
    sline(2, 9, UI_DIM, &l);
}

static void h_render_hangup(void)
{
    int r = 5;
    sstr(2, 3, UI_YELLOW, "HANG UP ON");
    for (int i = 0; g_hs_have && i < g_hs.n; i++) {
        const sb_peer_t* p = &g_hs.peer[i];
        if (p->where == SB_W_GONE) continue;
        h_action(HI_DROP, p->idx, r++, pname(p));
    }
    h_action(HI_BACK, 0, r + 1, "BACK");
}

static void h_render_call(void)
{
    int r = 5;
    sstr(2, 3, UI_YELLOW, "CALL AN ADDRESS");
    for (int i = 0; i < P->n_direct && i < 4; i++) {
        line_t l = { .n = 0 };
        lnumber(&l, P->direct[i]);
        h_mark(HI_DIAL, i, r);
        sline(4, r++, h_pal(HI_DIAL, i, UI_WHITE), &l);
    }
    h_action(HI_BACK, 0, r + 1, "BACK");
}

/* ---- the lobby (helper caps SB_CAP_LOBBY): everyone found is listed; ask one to play, then pick a game ---- */

static const sb_peer_t* h_partner(void) { return g_hs_have ? h_find_peer(&g_hs, g_hs.partner) : 0; }

static bool h_partnered(void) { return h_partner() != 0; }

static uint8_t h_game_flags(uint32_t id)
{
    for (int i = 0; i < g_games.n; i++)
        if (g_games.game[i].id == id) return g_games.game[i].flags;
    return SB_GAME_PLAYABLE;          /* a title we know but nobody listed: the player owns the disc */
}

static int lmark(line_t* l, const sb_peer_t* p)
{
    if (p->i_ready & SB_R_PARTNER) { ls(l, "PARTNER"); return UI_GREEN; }
    if (p->they_ready & SB_R_THEY_ASKED) { ls(l, "ASKED YOU"); return UI_GREEN; }
    if (p->i_ready & SB_R_ASKED) { ls(l, "ASKED"); return UI_YELLOW; }
    if (p->they_ready & SB_R_DECLINED) { ls(l, "SAID NO"); return UI_RED; }
    return -1;
}

static void lgame_why(line_t* l, uint8_t fl)
{
    if (fl & SB_GAME_PLAYABLE) ls(l, fl & SB_GAME_HERE ? (fl & SB_GAME_THEIRS ? "BOTH HAVE IT" : "THEY PUT IT IN")
                                                       : "PUT IT IN");
    else if (fl & SB_GAME_OTHER_VERSION) ls(l, "OTHER VERSION");
    else if (fl & SB_GAME_HERE) ls(l, "THEY DON'T HAVE IT");
    else ls(l, "YOU DON'T HAVE IT");
}

#define LOBBY_ROW_W 35      /* a player row after h_row's "> ": it ends at column 38, one short of the edge */

static void h_render_lobby(void)
{
    line_t l = { .n = 0 };
    int r = 3, n = g_hs_have ? g_hs.n : 0, shown = 0;
    const sb_peer_t* partner = h_partner();
    static const char* const k_lb[] = { "", "LOOKING", "ONLINE", "IDLE: OFFLINE", "OFFLINE", "FULL", "OFFLINE" };

    ls(&l, "YOU  "); ls(&l, g_me[0] ? g_me : "NO NAME"); lpad(&l, 20);
    ls(&l, g_hs.lobby < 7 ? k_lb[g_hs.lobby] : "");
    sline(2, r, g_hs.lobby == SB_LB_IN ? UI_GREEN : UI_WHITE, &l);
    r += 2;
    l.n = 0;
    ls(&l, "PLAYERS");
    if (n) { ls(&l, " "); lc(&l, (char)('0' + n / 10)); lc(&l, (char)('0' + n % 10)); }
    sline(2, r++, UI_YELLOW, &l);
    int prow = partner ? 4 : 7, at = -1, k = 0, namew = 6;
    for (int i = 0; i < n; i++) {
        if (!g_hs.peer[i].idx) continue;
        if (h_is(HI_OTHER, g_hs.peer[i].idx)) at = k;
        int w = (int)strnlen(pname(&g_hs.peer[i]), 12) + 1;
        if (w > namew) namew = w;
        k++;
    }
    if (at >= 0 && at < h_ptop) h_ptop = at;
    if (at >= h_ptop + prow) h_ptop = at - prow + 1;
    if (h_ptop > k - prow) h_ptop = k - prow > 0 ? k - prow : 0;
    k = 0;
    for (int i = 0; i < n; i++) {
        const sb_peer_t* p = &g_hs.peer[i];
        if (!p->idx) continue;
        bool vis = k >= h_ptop && k < h_ptop + prow;
        k++;
        line_t m = { .n = 0 };
        int mp = lmark(&m, p), end = m.n ? LOBBY_ROW_W - m.n - 1 : LOBBY_ROW_W;
        l.n = 0;
        ls(&l, pname(p));
        lpad(&l, namew);
        int pal = lwhere(&l, p);
        if (l.n > end) l.n = end;
        if (m.n) { lpad(&l, LOBBY_ROW_W - m.n); lsn(&l, m.b, m.n); }
        if (mp >= 0) pal = mp;
        else if (p->where == SB_W_MENU) pal = UI_WHITE;
        h_row(HI_OTHER, p->idx, vis ? r + shown++ : -1, pal, &l);
    }
    if (!n) sstr(4, r++, UI_DIM, g_hs.lobby == SB_LB_IN || g_hs.lobby == SB_LB_LOOKING ? "NOBODY ELSE YET"
                                                                                      : "NOT IN THE LOBBY");
    r += shown + 1;

    h_games_build();
    int first = r + 1, rows = 20 - first, gat = -1;
    for (int i = 0; i < h_ngame; i++) if (h_is(HI_GAME, i)) gat = i;
    if (rows < 1) rows = 1;
    if (gat >= 0 && gat < h_gtop) h_gtop = gat;
    if (gat >= h_gtop + rows) h_gtop = gat - rows + 1;
    if (h_gtop > h_ngame - rows) h_gtop = h_ngame - rows > 0 ? h_ngame - rows : 0;
    l.n = 0;
    if (partner) { ls(&l, "PICK A GAME WITH "); ls(&l, pname(partner)); }
    else ls(&l, "GAMES");
    if (g_games.flags & SB_F_GAMES_BUSY) ls(&l, " (READING)");
    sline(2, r, UI_YELLOW, &l);
    for (int i = 0; i < h_ngame; i++) {
        bool vis = i >= h_gtop && i < h_gtop + rows;
        uint32_t id = h_game[i];
        uint8_t fl = h_game_flags(id);
        int pal = UI_WHITE;
        l.n = 0;
        ltitle(&l, id);
        if (l.n > 17) l.n = 17;
        lpad(&l, 18);
        if (partner) {
            lgame_why(&l, fl);
            pal = fl & SB_GAME_PLAYABLE ? (id == g_hs.want ? UI_GREEN : UI_WHITE) : UI_DIM;
        } else {
            int before_n = l.n;
            lplayers_on(&l, id);
            pal = id == P->match_id ? UI_CYAN : l.n > before_n ? UI_GREEN : UI_WHITE;
        }
        if (id == g_pick && id != P->match_id) { l.n = 18; ls(&l, "PUT IT IN"); pal = UI_CYAN; }
        h_row(HI_GAME, i, vis ? first + i - h_gtop : -1, pal, &l);
    }
    h_action_at(HI_ONLINE, 2, 21, g_hs.lobby == SB_LB_OFFLINE ? "GO ONLINE" : "GO OFFLINE");
    if (P->n_direct) h_action_at(HI_CALL, 16, 21, "CALL");
    h_action_at(HI_RENAME, 22, 21, "RENAME");
}

static void h_render_lobby_player(void)
{
    const sb_peer_t* p = g_hs_have ? h_find_peer(&g_hs, h_peer) : 0;
    line_t l = { .n = 0 };
    int r = 6;
    if (!p) { sstr(2, 3, UI_DIM, "NOT CONNECTED NOW"); h_action(HI_BACK, 0, 6, "BACK"); return; }
    sstr(2, 3, UI_YELLOW, pname(p));
    if (p->where == SB_W_MENU && p->game) ls(&l, "ON ");
    int pal = lwhere(&l, p);
    sline(2, 4, pal, &l);
    if (p->where < SB_W_LOST || p->where >= SB_W_SWITCHING) {
        if ((p->they_ready & SB_R_THEY_ASKED) && !(p->i_ready & SB_R_PARTNER)) {
            sstr(2, r++, UI_GREEN, "WANTS TO PLAY WITH YOU");
            h_action(HI_ACCEPT, p->idx, r++, "ACCEPT");
            h_action(HI_DECLINE, p->idx, r++, "DECLINE");
        } else if (p->i_ready & SB_R_PARTNER) {
            sstr(2, r++, UI_GREEN, "YOU ARE PLAYING TOGETHER");
            h_action(HI_UNASK, p->idx, r++, "STOP PLAYING TOGETHER");
        } else if (p->i_ready & SB_R_ASKED) {
            sstr(2, r++, UI_YELLOW, "WAITING FOR AN ANSWER");
            h_action(HI_UNASK, p->idx, r++, "CANCEL THE ASK");
        } else {
            h_action(HI_ASK, p->idx, r++, "ASK TO PLAY");
        }
        h_action(HI_DROP, p->idx, r++, "HANG UP");
    }
    h_action(HI_BACK, 0, r + 1, "BACK");
}

/* What the status line says in the lobby; returns its colour. */
static int h_next_lobby(line_t* l)
{
    const sb_peer_t* partner = h_partner();
    if (h_busy) { ls(l, h_busy); return UI_CYAN; }
    if (!g_helper) { ls(l, "HELPER LOST. TRYING AGAIN"); return UI_RED; }
    if (g_hs.lobby == SB_LB_IDLE_LEFT) { ls(l, "LEFT THE LOBBY: IDLE. PRESS A BUTTON"); return UI_YELLOW; }
    if (g_hs.lobby == SB_LB_OFFLINE) { ls(l, "OFFLINE. GO ONLINE TO PLAY"); return UI_YELLOW; }
    if (partner && g_hs.want && g_hs.want == P->match_id) { ls(l, "STARTING WITH "); ls(l, pname(partner)); return UI_GREEN; }
    if (partner && g_hs.want) { ls(l, "PUT IN "); ltitle(l, g_hs.want); return UI_CYAN; }
    if (partner) { ls(l, "PICK A GAME TO PLAY WITH "); ls(l, pname(partner)); return UI_GREEN; }
    for (int i = 0; g_hs_have && i < g_hs.n; i++)
        if (g_hs.peer[i].idx && (g_hs.peer[i].they_ready & SB_R_THEY_ASKED)) {
            ls(l, pname(&g_hs.peer[i])); ls(l, " ASKED YOU TO PLAY"); return UI_GREEN;
        }
    for (int i = 0; g_hs_have && i < g_hs.n; i++)
        if (g_hs.peer[i].idx && (g_hs.peer[i].i_ready & SB_R_ASKED)) {
            ls(l, "WAITING FOR "); ls(l, pname(&g_hs.peer[i])); return UI_YELLOW;
        }
    if (g_pick && g_pick != P->match_id) { ls(l, "PUT IN "); ltitle(l, g_pick); return UI_CYAN; }
    if (g_hs.lobby == SB_LB_LOOKING) { ls(l, "LOOKING FOR PLAYERS..."); return UI_YELLOW; }
    if (g_hs_have && g_hs.n) { ls(l, "PICK A PLAYER TO ASK TO PLAY"); return UI_WHITE; }
    ls(l, "WAITING FOR PLAYERS");
    return UI_WHITE;
}

static void h_render(void)
{
    line_t l = { .n = 0 };
    for (int pass = 0; pass < 2; pass++) {
        lobby_scene_clear(&g_scene, UI_BG);
        h_n = 0;
        title_row();
        if (h_view == V_MAIN) { if (lobby()) h_render_lobby(); else h_render_main(); }
        else if (h_view == V_PLAYER) { if (lobby()) h_render_lobby_player(); else h_render_player(); }
        else if (h_view == V_HANGUP) h_render_hangup();
        else h_render_call();
        int at = -1;
        for (int i = 0; i < h_n; i++)
            if (h_items[i].kind == h_cur.kind && h_items[i].arg == h_cur.arg) at = i;
        if (!h_n) break;
        if (at >= 0) { h_at = at; break; }
        h_cur = h_items[h_at < h_n ? h_at : h_n - 1];
    }
    int pal = lobby() ? h_next_lobby(&l) : h_next(&l);
    if (l.n > 36) l.n = 36;
    sline(2, 23, pal, &l);
    if (h_event[0] && before(h_event_until) && !((int)strlen(h_event) == l.n && !memcmp(h_event, l.b, (size_t)l.n)))
        sstr(2, 24, h_event_pal, h_event);
    sstr(2, 26, UI_DIM, h_pending ? "B CANCELS" : h_view == V_MAIN ? "UP/DOWN MOVE   A SELECT" :
                                                                    "UP/DOWN MOVE   A SELECT   B BACK");
    g_dirty = true;
}

static void h_move(int d)
{
    int i = 0;
    while (i < h_n && !(h_items[i].kind == h_cur.kind && h_items[i].arg == h_cur.arg)) i++;
    if (h_n) h_cur = h_items[(i + d + h_n) % h_n];
}

static void h_go(int view, hitem_t cur)
{
    if (h_view == V_MAIN) h_main_cur = h_cur;
    h_view = view;
    h_cur = view == V_MAIN ? h_main_cur : cur;
}

/* Changes between two STATEs, said once on the event line. */
static void h_events(const sb_state_t* was, const sb_state_t* now)
{
    if ((was->flags & SB_F_FINDING) && !(now->flags & SB_F_FINDING)) {
        if (now->flags & SB_F_FIND_ERROR) h_say("COULD NOT REACH THE MATCHMAKER", 0, UI_RED);
        else if (now->flags & SB_F_FIND_NONE) h_say("NOBODY FOUND", 0, UI_YELLOW);
        else if (now->flags & SB_F_FIND_KNOWN) h_say("FOUND SOMEONE YOU HAVE ALREADY", 0, UI_YELLOW);
    }
    if (lobby() && now->partner && now->partner != was->partner) {
        const sb_peer_t* p = h_find_peer(now, now->partner);
        if (p) h_say_for("PLAYING WITH ", pname(p), UI_GREEN, 8);
        if (h_view == V_PLAYER) h_go(V_MAIN, h_cur);
    }
    if (lobby() && now->want && now->want != was->want && now->want != g_pick && now->want != h_my_want) {
        line_t l = { .n = 0 };
        ls(&l, " PICKED "); ltitle(&l, now->want);
        l.b[l.n < COLS ? l.n : COLS - 1] = '\0';
        const sb_peer_t* p = h_find_peer(now, now->partner);
        h_say_for(p ? pname(p) : "YOUR PARTNER", l.b, UI_GREEN, 10);
    }
    for (int i = 0; i < now->n; i++) {
        const sb_peer_t* p = &now->peer[i];
        if (!p->idx) continue;
        const sb_peer_t* q = h_find_peer(was, p->idx);
        if (!q) { if (p->where < SB_W_LOST && now->n > was->n) h_say(pname(p), " JOINED", UI_GREEN); continue; }
        if (lobby() && (p->they_ready & SB_R_THEY_ASKED) && !(q->they_ready & SB_R_THEY_ASKED) &&
            !(p->i_ready & SB_R_PARTNER)) {
            h_say_for(pname(p), " ASKED YOU TO PLAY", UI_GREEN, 10);
            if (h_view == V_MAIN && !h_busy) {             /* the answer is one press away */
                h_peer = p->idx;
                h_go(V_PLAYER, (hitem_t){ HI_ACCEPT, p->idx });
            }
            continue;
        }
        if (lobby() && (p->they_ready & SB_R_DECLINED) && !(q->they_ready & SB_R_DECLINED)) {
            h_say(pname(p), " SAID NO", UI_RED);
            continue;
        }
        if (p->where == SB_W_LOST && q->where != SB_W_LOST) h_say("CONNECTION LOST: ", pname(p), UI_RED);
        else if (p->where == SB_W_GONE && q->where != SB_W_GONE) h_say(pname(p), " HUNG UP", UI_RED);
        else if (p->where == SB_W_SWITCHING && (q->where != SB_W_SWITCHING || q->game != p->game)) {
            line_t l = { .n = 0 };
            ls(&l, " PICKED "); ltitle(&l, p->game);
            l.b[l.n < COLS ? l.n : COLS - 1] = '\0';
            h_say_for(pname(p), l.b, UI_GREEN, 10);
        }
        else if (q->where >= SB_W_AWAY && q->where != SB_W_SWITCHING && p->where < SB_W_AWAY)
            h_say(pname(p), " IS BACK", UI_GREEN);
        else if (!p->they_ready && q->they_ready && here(p)) h_say(pname(p), " CANCELLED", UI_YELLOW);
        else if (p->where == SB_W_MENU && p->game && (p->game != q->game || q->where == SB_W_SWITCHING)) {
            line_t l = { .n = 0 };
            ls(&l, " NOW ON "); ltitle(&l, p->game);
            l.b[l.n < COLS ? l.n : COLS - 1] = '\0';
            h_say(pname(p), l.b, UI_WHITE);
        }
    }
}

static void h_redial(const char* busy)
{
    h_busy = busy;
    h_render();
    present();
    helper_redial();
    h_busy = 0;
    h_prev_have = false;
    if (g_note[0]) { h_say_for(g_note, 0, UI_CYAN, 30); g_note[0] = '\0'; }
}

static void h_loading(uint32_t id);

static void h_poll(void)
{
    sb_start_t start;
    int r = sbc_poll(&g_hs, &start, h_page, h_touched, &h_page);
    if (r) h_touched = false;
    if (r == 2) {
        h_pending = 0;
        helper_start(&start);
        h_prev_have = false;
        h_view = V_MAIN;
        return;
    }
    if (r == 1) {
        g_hs_have = true;
        if (lobby() && g_hs.games_gen != g_games.gen) g_games_want = true;
        static uint32_t loaded;
        if (lobby() && g_hs.want && g_hs.want != P->match_id && (g_hs.want_flags & 1) && !h_busy && loaded != g_hs.want) {
            loaded = g_hs.want;
            h_loading(g_hs.want);                   /* the partner's pick: this system is loading it */
            return;
        }
        if (g_games_want && !(g_hs.flags & SB_F_GAMES_BUSY)) {
            sb_games_t gs;
            if (sbc_games(&gs)) { g_games = gs; g_games_want = (gs.flags & SB_F_GAMES_BUSY) != 0; }
        } else if (g_hs.flags & SB_F_GAMES_BUSY) {
            g_games.flags |= SB_F_GAMES_BUSY;
            g_games_want = true;
        }
        learn_titles();
        if (h_prev_have) h_events(&h_prev, &g_hs);
        h_prev = g_hs;
        h_prev_have = true;
        return;
    }
    g_hs_have = false;
    g_helper = false;
    h_redial("CALLING THE HELPER AGAIN");
}

/* Screens with their own loop (rename) keep the helper polled, or it would show this Saturn as OFF. */
static void h_keepalive(void)
{
    static uint32_t next;
    sb_start_t start;
    if (!g_helper || before(next)) return;
    next = g_frames + g_fps / 2u;
    if (sbc_poll(&g_hs, &start, h_page, true, &h_page) == 0) g_helper = false;
}

static void h_fail(const char* what)
{
    h_say(sbc_error == SB_E_OTHER_GAME ? "THEY ARE ON ANOTHER GAME" :
          sbc_error == SB_E_BUSY ? "A GAME IS ALREADY STARTING" :
          sbc_error == SB_E_NO_PEER ? "THEY ARE NOT CONNECTED NOW" : what, 0, UI_RED);
}

/* The helper loads the disc (MiSTer) and this Saturn is reset under us; if it is still here, it did not. */
static void h_loading(uint32_t id)
{
    static char busy[COLS + 1];
    line_t l = { .n = 0 };
    ls(&l, "LOADING "); ltitle(&l, id);
    if (l.n > 36) l.n = 36;
    memcpy(busy, l.b, (size_t)l.n);
    busy[l.n] = '\0';
    h_busy = busy;
    uint32_t end = g_frames + 20u * g_fps;
    while (before(end)) { h_render(); present(); tick_quiet(); wait_frames(1); }
    h_busy = 0;
    g_pick = id;
    h_say("THE DISC DID NOT LOAD. PUT IT IN", 0, UI_RED);
}

static void h_pick(uint32_t id)
{
    line_t l = { .n = 0 };
    ltitle(&l, id);
    l.b[l.n < COLS ? l.n : COLS - 1] = '\0';
    if (id == P->match_id && !(lobby() && h_partnered())) { h_say("THIS DISC IS ", l.b, UI_CYAN); g_pick = 0; return; }
    if (!(sbc_helper_caps & SB_CAP_GAMES)) { g_pick = id; h_say_for("PUT IN ", l.b, UI_CYAN, 30); return; }
    if (lobby() && h_partnered() && !(h_game_flags(id) & SB_GAME_PLAYABLE)) {
        line_t w = { .n = 0 };
        lgame_why(&w, h_game_flags(id));
        w.b[w.n < COLS ? w.n : COLS - 1] = '\0';
        h_say(w.b, 0, UI_RED);
        return;
    }
    int r = sbc_pick(id);
    if (r >= 0 && lobby() && h_partnered()) h_my_want = id;
    if (r < 0) { h_fail(sbc_error == SB_E_LAUNCH ? "THE HELPER COULD NOT LOAD IT" :
                        sbc_error == SB_E_NOT_PLAYABLE ? "YOU CANNOT BOTH PLAY IT" : "THE HELPER DID NOT TAKE IT");
                 return; }
    if (r == 2) { h_say("STARTING ", l.b, UI_GREEN); return; }
    if (r == 1) { h_loading(id); return; }
    g_pick = id;
    h_say_for("PUT IN ", l.b, UI_CYAN, 30);
}

static void h_select(void)
{
    hitem_t it = h_cur;
    const sb_peer_t* p = g_hs_have ? h_find_peer(&g_hs, it.arg) : 0;
    if (!g_helper && it.kind != HI_BACK && it.kind != HI_OTHER && it.kind != HI_CALL && it.kind != HI_HANGUP &&
        it.kind != HI_GAME) {
        h_say("THE HELPER IS NOT ANSWERING", 0, UI_RED);
        return;
    }
    switch (it.kind) {
    case HI_ASK:
    case HI_ACCEPT:
        if (!sbc_ask(it.arg)) h_fail("THE HELPER DID NOT TAKE IT");
        else if (it.kind == HI_ASK) h_say("ASKED ", p ? pname(p) : "THEM", UI_YELLOW);
        h_go(V_MAIN, it);
        break;
    case HI_DECLINE:
        if (!sbc_answer(it.arg, false)) h_fail("THE HELPER DID NOT TAKE IT");
        h_go(V_MAIN, it);
        break;
    case HI_UNASK:
        if (!sbc_unready()) h_fail("THE HELPER DID NOT CANCEL");
        h_go(V_MAIN, it);
        break;
    case HI_ONLINE:
        if (!sbc_online(g_hs.lobby == SB_LB_OFFLINE)) h_fail("THE HELPER DID NOT TAKE IT");
        break;
    case HI_CANCEL:
        h_pending = 0;
        (void)sbc_unready();
        h_busy = 0;
        break;
    case HI_HERE:
        if (!p) break;
        if (p->i_ready) { if (!sbc_unready()) h_fail("THE HELPER DID NOT CANCEL"); }
        else if (!sbc_ready(p->idx, P->match_id)) h_fail("THE HELPER DID NOT TAKE READY");
        break;
    case HI_OTHER:
        if (!lobby() && p && on_game(p) && p->game != P->match_id) { h_pick(p->game); break; }
        h_peer = it.arg;
        if (!lobby() || !p) { h_go(V_PLAYER, (hitem_t){ HI_BACK, 0 }); break; }
        h_go(V_PLAYER, (hitem_t){ (uint8_t)((p->they_ready & SB_R_THEY_ASKED) && !(p->i_ready & SB_R_PARTNER) ? HI_ACCEPT :
                                            p->i_ready & (SB_R_PARTNER | SB_R_ASKED) ? HI_UNASK : HI_ASK), p->idx });
        break;
    case HI_GAME:
        if (it.arg < h_ngame) h_pick(h_game[it.arg]);
        break;
    case HI_FIND:
        if (g_hs.flags & SB_F_FINDING) { if (!sbc_cancel_find()) h_fail("THE HELPER DID NOT STOP"); }
        else if (!sbc_find(SB_ROLE_AUTO, 0)) h_fail("THE HELPER DID NOT START LOOKING");
        break;
    case HI_CALL:
        h_go(V_CALL, (hitem_t){ HI_DIAL, 0 });
        break;
    case HI_RENAME:
        if (rename_screen(true)) h_say("YOU ARE NOW ", g_me, UI_GREEN);
        break;
    case HI_HANGUP:
        h_go(V_HANGUP, (hitem_t){ HI_BACK, 0 });
        for (int i = 0; g_hs_have && i < g_hs.n; i++)
            if (g_hs.peer[i].where != SB_W_GONE) { h_cur = (hitem_t){ HI_DROP, g_hs.peer[i].idx }; break; }
        break;
    case HI_DROP: {
        char name[13] = "PLAYER";
        if (p) memcpy(name, pname(p), 13);
        if (sbc_drop(it.arg)) h_say("YOU HUNG UP ON ", name, UI_YELLOW);
        else h_fail("THE HELPER DID NOT HANG UP");
        h_go(V_MAIN, it);
        break;
    }
    case HI_DIAL: {
        line_t l = { .n = 0 };
        lnumber(&l, P->direct[it.arg]);
        l.b[l.n < COLS ? l.n : COLS - 1] = '\0';
        if (sbc_find(SB_ROLE_DIRECT, P->direct[it.arg])) h_say("CALLING ", l.b, UI_YELLOW);
        else h_fail("THE HELPER DID NOT TAKE IT");
        h_go(V_MAIN, it);
        break;
    }
    default:
        h_go(V_MAIN, it);
        break;
    }
}

static void __attribute__((noreturn)) helper_ui(void)
{
    uint32_t next_poll = g_frames;
    uint16_t prev = 0xFFFF;

    h_cur = h_main_cur = (hitem_t){ HI_GAME, 0 };
    h_games_build();
    for (int i = h_ngame - 1; i >= 0; i--)
        if (h_game[i] != P->match_id) h_cur = h_main_cur = (hitem_t){ HI_GAME, (uint8_t)i };
    if (g_note[0]) { h_say_for(g_note, 0, UI_CYAN, 30); g_note[0] = '\0'; }
    g_keepalive = h_keepalive;
    if (!g_me[0]) (void)rename_screen(false);
    if (lobby() && sbc_pending_game == P->match_id) {     /* both picked this game: no menu, straight to the start */
        static char busy[COLS + 1];
        line_t l = { .n = 0 };
        ls(&l, "STARTING "); ltitle(&l, P->match_id); ls(&l, " WITH "); ls(&l, sbc_pending_name);
        if (l.n > 36) l.n = 36;
        memcpy(busy, l.b, (size_t)l.n);
        busy[l.n] = '\0';
        h_busy = busy;
        h_pending = P->match_id;
        h_pending_until = g_frames + 90u * g_fps;
        memcpy(h_pending_name, sbc_pending_name, sizeof(h_pending_name));
    } else if (lobby() && sbc_pending_game) {
        line_t l = { .n = 0 };
        ls(&l, "PUT IN "); ltitle(&l, sbc_pending_game);
        l.b[l.n < COLS ? l.n : COLS - 1] = '\0';
        h_say_for(l.b, 0, UI_CYAN, 30);
    }
    for (;;) {
        g_scene_own = true;
        if (g_result[0]) { h_say(g_result, 0, UI_RED); g_result[0] = '\0'; }
        if (h_pending && !before(h_pending_until)) {
            h_pending = 0;
            h_busy = 0;
            h_say(h_pending_name, " DID NOT ARRIVE", UI_RED);
        }
        h_render();
        tick();
        uint16_t p = pad_pressed(&prev);
        if (p) h_touched = true;
        if (h_pending) {
            if (p & PAD_B) { h_cur = (hitem_t){ HI_CANCEL, 0 }; h_select(); }
            p = 0;
        }
        if (p & PAD_UP) h_move(-1);
        if (p & PAD_DOWN) h_move(1);
        if ((p & PAD_B) && h_view != V_MAIN) h_go(V_MAIN, h_cur);
        else if (p & PAD_A) {
            h_select();
            prev = 0xFFFF;
            next_poll = g_frames;
        }
        if (g_helper && !before(next_poll)) {
            next_poll = g_frames + g_fps / 2u;
            h_poll();
        } else if (!g_helper && !before(g_helper_retry)) {
            h_redial("CALLING THE HELPER AGAIN");
        }
        wait_frames(1);
    }
}

/* ---- the shared online panel (panel/), drawn as the lobby disc draws it: a lobby helper's screen ---- */

#ifndef LOBBY_VERSION
#define LOBBY_VERSION "dev"
#endif

static panel_t PN;
static char    g_pn_footer[40];

static const char* pn_title(void* u, uint32_t id) { (void)u; return id == P->match_id ? my_title() : 0; }

static panel_host_t g_pn_host = { 0, pn_title, 0, 0, " None in the online folder", g_pn_footer, 0, 0, 1, 1,
                                   "Back to the Satiator menu" };

static void pn_show(void) { panel_draw(&PN, &screen_ops); }

static void pn_online(void)
{
    if (g_helper) panel_set_online(&PN, 1, 0, g_me);
    else panel_set_online(&PN, 0, "The call to the helper ended", 0);
}

static int pn_repeat(int* held)
{
    int v = (*held)++;
    if (!v) return 1;
    v -= 30;
    if (v < 0) return 0;
    return (v > 0x20 && !(v & 1)) || !(v & 3);
}

/* Presses latched by tick_quiet, with the Satiator menu's d-pad repeat. */
static unsigned pn_presses(void)
{
    static const uint16_t dirs[4] = { PAD_UP, PAD_DOWN, PAD_LEFT, PAD_RIGHT };
    static const unsigned to[4] = { PANEL_UP, PANEL_DOWN, PANEL_LEFT, PANEL_RIGHT };
    static int held[4];
    uint16_t once = g_pad_edges, now = g_pad_prev == 0xFFFF ? 0 : g_pad_prev;
    unsigned out = 0;
    g_pad_edges = 0;
    for (int i = 0; i < 4; i++) {
        if (once & dirs[i]) { held[i] = 1; out |= to[i]; }
        else if (now & dirs[i]) { if (pn_repeat(&held[i])) out |= to[i]; }
        else held[i] = 0;
    }
    if (once & PAD_A) out |= PANEL_A;
    if (once & PAD_B) out |= PANEL_B;
    if (once & PAD_C) out |= PANEL_C;
    if (once & PAD_START) out |= PANEL_START;
    if (once & (PAD_X | PAD_Y | PAD_Z | PAD_L | PAD_R)) out |= 0x100;    /* a touch for the idle timer only */
    return out;
}

static bool pn_rename(bool can_back)
{
    text_again();
    bool ok = rename_screen(can_back);
    g_panel = true;
    screen_init();
    pn_online();
    return ok;
}

static void pn_caption(char out[40], const char* a, uint32_t game, const char* b, const char* c)
{
    line_t l = { .n = 0 };
    ls(&l, a); ltitle(&l, game); if (b) ls(&l, b); if (c) ls(&l, c);
    if (l.n > 36) l.n = 36;
    memcpy(out, l.b, (size_t)l.n);
    out[l.n] = '\0';
}

/* A START for this disc: helper_start returns only if the game did not start. */
static void pn_start(const sb_start_t* s)
{
    char cap[40];
    pn_caption(cap, "Starting ", s->game, " with ", s->name[0] ? s->name : "PLAYER");
    panel_busy(&PN, cap);
    pn_show();
    helper_start(s);
    panel_busy(&PN, 0);
    pn_online();
    if (g_helper) panel_message(&PN, "Online", g_result);
}

/* A LOAD (a Satiator): find the game's folder on the SD card, say LOADING, mount and boot it. Returns only if the boot
 * did not happen; this disc is then put back in the drive. */
static void pn_load(const sb_load_t* l)
{
    static char dir[SAT_DIR_MAX], own[SAT_DIR_MAX];
    char cap[40], msg[40];
    pn_caption(cap, "Loading ", l->game, "...", 0);
    panel_busy(&PN, cap);
    pn_show();
    int r = sat_find(l->game, dir, P->match_id, own);
    if (r <= 0) {
        (void)sbc_loading(l->game, true);
        panel_busy(&PN, 0);
        pn_caption(msg, "", l->game, r < 0 ? ": no Satiator answered" : " is not in /online", 0);
        panel_message(&PN, "Online", msg);
        return;
    }
    if (!sbc_loading(l->game, false)) { panel_busy(&PN, 0); return; }
    g_helper = false;                       /* the helper ends the call side once we are silent (LOADING) */
    link_close();
    r = sat_launch(dir);
    if (own[0]) (void)sat_mount(own);
    panel_busy(&PN, 0);
    pn_online();
    line_t m = { .n = 0 };
    ls(&m, "The disc did not boot (step ");
    if (r < 0) { lc(&m, '-'); r = -r; }
    lx(&m, (uint32_t)r, 2);
    ls(&m, ")");
    memcpy(msg, m.b, (size_t)m.n);
    msg[m.n] = '\0';
    panel_message(&PN, "Online", msg);
}

static void __attribute__((noreturn)) panel_ui(void)
{
    uint32_t next_poll = g_frames, retry_at = 0, loading_until = 0, pending_until = 0;
    int misses = 0, backoff = 0;
    char pending_name[13];

    g_keepalive = h_keepalive;
    g_pn_host.loads_discs = g_sat > 0;
    if (!g_me[0]) (void)pn_rename(false);
    panel_busy(&PN, 0);
    pn_online();
    if (sbc_pending_game == P->match_id && (sbc_helper_caps & SB_CAP_ROOMS)) {
        PN.opening = 2;                         /* a room's start: its screen says who is still loading */
    } else if (sbc_pending_game == P->match_id) {     /* both picked this game: no menu, straight to the start */
        char cap[40];
        memcpy(pending_name, sbc_pending_name, sizeof(pending_name));
        pn_caption(cap, "Starting ", P->match_id, " with ", pending_name);
        panel_busy(&PN, cap);
        pending_until = g_frames + 90u * g_fps;
    }
    for (;;) {
        uint32_t f = g_frames;
        while (f == g_frames) tick_quiet();
        unsigned in = pn_presses();
        if (pending_until) {
            if (in & PANEL_B) {
                (void)sbc_unready();
                pending_until = 0;
                panel_busy(&PN, 0);
            } else if (!before(pending_until)) {
                char msg[40];
                line_t l = { .n = 0 };
                ls(&l, pending_name); ls(&l, " did not arrive.");
                memcpy(msg, l.b, (size_t)l.n);
                msg[l.n] = '\0';
                pending_until = 0;
                panel_busy(&PN, 0);
                panel_message(&PN, "Online", msg);
            }
            in = 0;
        }
        int ev = panel_input(&PN, in);
        if (ev == PANEL_EV_RENAME) (void)pn_rename(true);
        if (ev == PANEL_EV_CALL) { backoff = 0; retry_at = g_frames; }
        if (ev == PANEL_EV_EXIT) {
            panel_busy(&PN, "Back to the Satiator menu...");
            pn_show();
            bool sat = to_satiator();
            panel_busy(&PN, 0);
            pn_online();
            panel_message(&PN, "Online", sat ? "The Satiator menu did not load." : "No Satiator answered.");
            backoff = 0;
            retry_at = g_frames;
        }
        if (ev == PANEL_EV_POLL) next_poll = g_frames;
        if (!g_helper && retry_at && !before(retry_at)) {
            panel_busy(&PN, "Connecting...");
            pn_show();
            helper_redial();
            panel_busy(&PN, 0);
            pn_online();
            retry_at = g_helper || backoff >= 3 ? 0 : g_frames + (5u << backoff++) * g_fps;
            next_poll = g_frames;
        }
        if (g_helper && !before(next_poll)) {
            int r = panel_poll(&PN);
            next_poll = g_frames + g_fps / 2u;
            if (r == 0) {
                if (sbc_error == SB_E_CALL_ENDED || saturn_io_modem_dcd() != 1 || ++misses >= 4) {
                    g_helper = false;
                    link_close();
                    pn_online();
                    backoff = 0;
                    retry_at = g_frames + 5u * g_fps;
                }
            } else {
                misses = 0;
            }
            if (r == 2 && PN.start.game == P->match_id) { pending_until = 0; pn_start(&PN.start); }
            else if (r == 2) (void)sbc_unready();
            if (r == 3 && g_sat > 0) {
                pn_load(&PN.load);
                if (!g_helper) { backoff = 0; retry_at = g_frames; }
            }
        }
        if (panel_loading(&PN) && !loading_until) loading_until = g_frames + 20u * g_fps;
        if (!panel_loading(&PN)) loading_until = 0;
        else if (!before(loading_until)) {    /* the helper's load_core resets this console; it did not */
            panel_busy(&PN, 0);
            panel_message(&PN, "Online", "The disc did not load. Put it in.");
        }
        if (PN.dirty) pn_show();
    }
}

static void __attribute__((noreturn)) helper_main(void)
{
    r_status = H_STATUS; r_result = H_RESULT; r_peer = H_STATUS - 1;
    g_pad_tick = true;
    if (lobby() && helper_peers()) {
        if (!g_panel) { g_panel = true; screen_init(); }
        panel_ui();
    }
    text_again();
    if (helper_peers()) helper_ui();
    switchboard();
}

/* Contract flows A1 and B: true if the daemon speaks AT*NL v2. *held: a held call is up. */
static bool probe(bool* held)
{
    *held = false;
    if (!link_open()) return false;
    if (saturn_io_modem_dcd() != 1) {
        nlc_drain();
        if (nlc_version()) return true;
        link_close();
        return false;
    }
    sput(H_STATUS, C_YELLOW, "  REJOINING THE CALL");
    present();
    nlc_escape();
    bool ok = nlc_version();
    if (!ok) { nlc_escape(); ok = nlc_version(); }
    if (!ok) {
        (void)nlc_cmd("ATH0", 0, 0);
        link_close();
        return false;
    }
    nlc_status_t st;
    if (!nlc_status(&st) || st.link == 0) return true;
    if (!st.held) { (void)nlc_cmd("ATH0", 0, 0); return true; }
    *held = true;
    return true;
}

int main(void)
{
    bool held;

    g_fps = (TVSTAT & 0x0001) ? 50 : 60;
    if (!payload_ok()) {
        text_init();
        sput(R_TITLE, C_RED, "SWITCHBOARD: NO PAYLOAD (RUN MKDISC.PY)");
        for (;;) tick();
    }
    for (int r = 0; r < ROWS; r++) { memset(g_text[r], ' ', COLS); g_color[r] = C_WHITE; }
    sput(0, C_CYAN, "SWITCHBOARD");
    sput(H_STATUS, C_YELLOW, "  CHECKING THE MODEM");
    {
        line_t l = { .n = 0 };
        ls(&l, "v" LOBBY_VERSION);
        if (l.n > 36) l.n = 36;
        memcpy(g_pn_footer, l.b, (size_t)l.n);
    }
    g_panel = true;                         /* a lobby helper's screen from the first frame: one look everywhere */
    screen_init();
    panel_init(&PN, &g_pn_host);
    panel_busy(&PN, "Connecting...");
    pn_show();
    if (helper_boot()) helper_main();
    text_again();
    bool v2 = probe(&held);
    if (!v2 && g_helper_expected) {
        g_pad_tick = true;
        if (helper_call_again(4)) helper_main();
    }
    if (!v2) legacy_menu();

    r_status = H_STATUS; r_result = H_RESULT; r_peer = H_STATUS - 1;
    g_pad_tick = true;
    if (!nlc_get_name(g_me)) g_me[0] = '\0';
    if (held) attach();
    switchboard();
}
