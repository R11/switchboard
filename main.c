/* switchboard: replaces XBAND OS on an XBAND disc. Connects, agrees role/seed/names
 * with the peer switchboard, then leaves the machine as XBAND OS does and enters the game.
 * With a helper (sbc.h) the name and game live on its control channel; otherwise, on a daemon
 * that speaks AT*NL (nlc.h), one call is kept across disc changes. */

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#include <saturn_io/at.h>
#include <saturn_io/net.h>
#include <saturn_base/font_8x8.h>

#include "nlc.h"
#include "sbc.h"
#include "xos_launch.h"

#define REG8(a)  (*(volatile uint8_t*)(a))
#define REG16(a) (*(volatile uint16_t*)(a))
#define VDP2_REG(off) REG16(0x25F80000u + (off))
#define VDP2_VRAM     ((volatile uint16_t*)0x25E00000u)
#define TVSTAT        VDP2_REG(0x04)

/* ---- payload appended by mkdisc.py (big-endian, layout shared with it) ---- */

typedef struct {
    char     magic[4];          /* "FDP2" */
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

static uint32_t align4(uint32_t v) { return (v + 3u) & ~3u; }

static bool payload_ok(void)
{
    P = (const fd_payload_t*)__payload;
    if (memcmp(P->magic, "FDP2", 4) != 0) return false;
    g_lib = __payload + sizeof(fd_payload_t);
    g_ip  = g_lib + align4(P->lib_size);
    g_fld = g_ip + align4(P->ip_size);
    return P->lib_size >= XOS_RECORD_SIZE && P->ip_size >= 0x200 && P->fld_size > 0;
}

/* ---- display: NBG0 512x256 RGB555 bitmap, 8x16 cells ---- */

#define COLS 40
#define ROWS 14
#define C_BG     0x8000
#define C_WHITE  0xFFFF
#define C_GREEN  0x83E0
#define C_RED    0x801F
#define C_YELLOW 0x83FF
#define C_CYAN   0xFFE0
#define C_GREY   0xC631

static char     g_text[ROWS][COLS];
static uint16_t g_color[ROWS];
static uint32_t g_drawn[ROWS][COLS];

static void vdp2_init(void)
{
    for (uint32_t off = 0; off < 0x120; off += 2) VDP2_REG(off) = 0;
    for (uint32_t i = 0; i < 512u * 256u; i++) VDP2_VRAM[i] = C_BG;
    VDP2_REG(0x10) = 0x4444;
    VDP2_REG(0x12) = 0xFFFF;
    VDP2_REG(0x14) = 0x4444;
    for (uint32_t off = 0x16; off <= 0x1E; off += 2) VDP2_REG(off) = 0xFFFF;
    VDP2_REG(0x20) = 0x0001;   /* BGON: NBG0 */
    VDP2_REG(0x28) = 0x0032;   /* NBG0 bitmap 512x256, 32768 colours */
    VDP2_REG(0x78) = 0x0001;
    VDP2_REG(0x7C) = 0x0001;
    VDP2_REG(0xF8) = 0x0007;
    VDP2_REG(0x00) = 0x8000;   /* display on, 320x224 */
    for (int r = 0; r < ROWS; r++) {
        memset(g_text[r], ' ', COLS);
        g_color[r] = C_WHITE;
        for (int c = 0; c < COLS; c++) g_drawn[r][c] = 0xFFFFFFFFu;
    }
}

static void draw_cell(int row, int col, char ch, uint16_t color)
{
    const uint8_t* g = (ch >= 32 && ch <= 126) ? &saturn_font_8x8[(ch - 32) * 8] : 0;
    volatile uint16_t* p = VDP2_VRAM + (row * 16) * 512 + col * 8;
    for (int y = 0; y < 8; y++) {
        uint8_t bits = g ? g[y] : 0;
        for (int x = 0; x < 8; x++) {
            uint16_t v = (bits & (0x80 >> x)) ? color : C_BG;
            p[x] = v;
            p[x + 512] = v;
        }
        p += 1024;
    }
}

static void present(void)
{
    for (int r = 0; r < ROWS; r++)
        for (int c = 0; c < COLS; c++) {
            uint32_t key = ((uint32_t)g_color[r] << 8) | (uint8_t)g_text[r][c];
            if (g_drawn[r][c] != key) {
                draw_cell(r, c, g_text[r][c], g_color[r]);
                g_drawn[r][c] = key;
            }
        }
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

void tick(void)
{
    bool vb = (TVSTAT & 0x0008) != 0;
    if (vb && !g_last_vb) {
        g_frames++;
        present();
        if (g_pad_tick) {
            uint16_t now = pad_read();
            g_pad_edges |= (uint16_t)(now & ~g_pad_prev);
            g_pad_prev = now;
        }
    }
    g_last_vb = vb;
}

void tick_quiet(void)
{
    bool vb = (TVSTAT & 0x0008) != 0;
    if (vb && !g_last_vb) g_frames++;
    g_last_vb = vb;
}

bool before(uint32_t deadline) { return (int32_t)(g_frames - deadline) < 0; }

static void wait_frames(uint32_t n)
{
    uint32_t end = g_frames + n;
    while (before(end)) tick();
}

/* ---- port 1 digital pad through SMPC INTBACK ---- */

#define SMPC_COMREG 0x2010001Fu
#define SMPC_SR     0x20100061u
#define SMPC_SF     0x20100063u
#define SMPC_IREG(n) (0x20100001u + 2u * (n))
#define SMPC_OREG(n) (0x20100021u + 2u * (n))

enum { PAD_B = 1, PAD_C = 2, PAD_A = 4, PAD_START = 8,
       PAD_UP = 16, PAD_DOWN = 32, PAD_LEFT = 64, PAD_RIGHT = 128,
       PAD_L = 0x800, PAD_Z = 0x1000, PAD_Y = 0x2000, PAD_X = 0x4000, PAD_R = 0x8000 };

static bool smpc_idle(void)
{
    for (uint32_t i = 0; i < 200000u; i++)
        if (!(REG8(SMPC_SF) & 1)) return true;
    return false;
}

/* Either port's digital or 3D pad; the bench's virtual pad may sit on port 2. */
static uint16_t pad_read(void)
{
    if (!smpc_idle()) return 0;
    REG8(SMPC_SF) = 1;
    REG8(SMPC_IREG(0)) = 0x00;   /* no SMPC status */
    REG8(SMPC_IREG(1)) = 0x08;   /* peripheral data, 15-byte mode */
    REG8(SMPC_IREG(2)) = 0xF0;
    REG8(SMPC_COMREG) = 0x10;    /* INTBACK */
    if (!smpc_idle()) return 0;
    uint16_t held = 0;
    int o = 0;
    for (int port = 0; port < 2 && o < 30; port++) {
        uint8_t st = REG8(SMPC_OREG(o++));
        if ((st & 0xF0) != 0xF0 || (st & 0x0F) == 0) continue;
        uint8_t id = REG8(SMPC_OREG(o));
        uint16_t raw = (uint16_t)((REG8(SMPC_OREG(o + 2)) << 8) | REG8(SMPC_OREG(o + 1)));
        if ((st & 0x0F) == 1 && (id == 0x02 || id == 0x16)) held |= (uint16_t)~raw;
        o += 1 + (id & 0x0F);
    }
    if (REG8(SMPC_SR) & 0x20) REG8(SMPC_IREG(0)) = 0x40;   /* break the rest */
    return held;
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
                   bool keep_call)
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
    };
    if (online && saturn_io_handover() != SATURN_IO_OK) { fail("HANDOVER FAILED", ""); return; }
    (void)smpc_idle();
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
    if (a == AGREE_OK) { launch(master, number, seed, peer_name, true, false); return; }
    if (a == AGREE_CALL_ENDED) fail("NO CALL: ", "NO CARRIER");
    else fail("NO AGREEMENT: ", agree_name(a));
    saturn_io_disconnect();
    saturn_io_shutdown();
}

static void show_menu(void)
{
    line_t l = { .n = 0 };
    sput(R_TITLE, C_CYAN, "SWITCHBOARD");
    ls(&l, "GAME "); lsn(&l, P->title, 32);
    lput(R_GAME, C_WHITE, &l);
    l.n = 0; ls(&l, "A  DIAL "); lsn(&l, P->dial, 24); lput(R_OPT0, C_WHITE, &l);
    l.n = 0; ls(&l, "B  WAIT "); lsn(&l, P->wait, 24); lput(R_OPT1, C_WHITE, &l);
    for (int i = 0; i < 4; i++) {
        l.n = 0;
        if (i < P->n_direct) {
            ls(&l, k_direct_lbl[i]); ls(&l, "  DIAL "); lsn(&l, P->direct[i], 24);
        }
        lput(R_OPT2 + i, C_WHITE, &l);
    }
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
        if (pressed & PAD_A) legacy_session(true, P->dial);
        else if (pressed & PAD_B) legacy_session(false, P->wait);
        else if (pressed & PAD_START) launch(true, P->dial, 1, "NO CALL", false, false);   /* launch test */
        else for (int i = 0; i < P->n_direct; i++)
            if (pressed & k_direct_btn[i]) { legacy_session(true, P->direct[i]); break; }
        if (pressed) { prev = 0xFFFF; sput(R_STATUS, C_GREY, "  CHOOSE A ROLE"); }
        wait_frames(1);
    }
}

/* ---- the switchboard on an AT*NL daemon: name, game, one call across disc changes ---- */

enum { H_STATUS = 12, H_RESULT = 13 };

static const struct { uint32_t id; const char* title; } k_titles[] = {
    { 0xA007FED9u, "DIE HARD ARCADE H7" },
    { 0x299ABC16u, "LAST BRONX H9" },
};

/* Titles of peers' discs, from the helper (TITLE?). */
static struct { uint32_t id; char title[25]; } g_peer_titles[8];
static int g_npeer_titles;

static void ltitle(line_t* l, uint32_t id)
{
    for (unsigned i = 0; i < sizeof(k_titles) / sizeof(k_titles[0]); i++)
        if (k_titles[i].id == id) { ls(l, k_titles[i].title); return; }
    if (id == P->match_id) { lsn(l, P->title, 31); return; }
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

static bool helper_hello(void)
{
    char name[13];
    if (!sbc_hello(P->match_id, P->title, name)) return false;
    memcpy(g_me, name, sizeof(name));
    if (!sbc_my_game(P->match_id, P->title)) set_result("THE HELPER DID NOT TAKE THE GAME", 0);
    g_helper = true;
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
    if (saturn_io_init(&cfg) != SATURN_IO_OK) return false;
    g_open = true;
    if (saturn_io_connect() != SATURN_IO_OK) { link_close(); return false; }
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
        if (saturn_io_modem_dcd() == 1) return false;
    }
    return helper_dial();
}

static void helper_leave(void)
{
    if (!g_helper) return;
    g_helper = false;
    sbc_bye(0);
    helper_hang_up();
    link_close();
}

static bool set_name(const char* t)
{
    if (g_helper) return sbc_set_name(t);
    return link_open() && nlc_set_name(t);
}

/* ---- name entry: a letter grid ---- */

#define K_DEL  0x7F
#define K_DONE '\r'

typedef struct { uint8_t row, x; char value; const char* label; } grid_key_t;
static grid_key_t g_keys[13 * 3 + 5];
static int   g_nkeys;

static void keys_build(void)
{
    static const char* rows[3] = { "ABCDEFGHIJKLM", "NOPQRSTUVWXYZ", "0123456789.!?" };
    static const grid_key_t last[5] = { { 3, 2, '_', 0 }, { 3, 5, '-', 0 }, { 3, 8, ' ', "SPACE" },
                                   { 3, 16, K_DEL, "DELETE" }, { 3, 25, K_DONE, "DONE" } };
    g_nkeys = 0;
    for (int r = 0; r < 3; r++)
        for (int i = 0; i < 13; i++)
            g_keys[g_nkeys++] = (grid_key_t){ (uint8_t)r, (uint8_t)(2 + 3 * i), rows[r][i], 0 };
    for (int i = 0; i < 5; i++) g_keys[g_nkeys++] = last[i];
}

static int key_len(const grid_key_t* k) { return k->label ? (int)strlen(k->label) : 1; }

static int key_move(int sel, int dx, int dy)
{
    const grid_key_t* k = &g_keys[sel];
    if (dx) {
        int j = sel + dx;
        if (j < 0 || j >= g_nkeys || g_keys[j].row != k->row) {
            j = sel;     /* wrap within the row */
            while (j - dx >= 0 && j - dx < g_nkeys && g_keys[j - dx].row == k->row) j -= dx;
        }
        return j;
    }
    int row = (k->row + 4 + dy) % 4, best = sel, dist = 99;
    for (int j = 0; j < g_nkeys; j++) {
        int d = g_keys[j].x - k->x;
        if (d < 0) d = -d;
        if (g_keys[j].row == row && d < dist) { dist = d; best = j; }
    }
    return best;
}

static void show_name_editor(const char* buf, int sel, const char* note, uint16_t note_color)
{
    line_t l = { .n = 0 };
    clear_rows(0, ROWS - 1);
    sput(0, C_CYAN, "CHOOSE YOUR NAME");
    ls(&l, "NAME  "); ls(&l, buf);
    if (strlen(buf) < 12) lc(&l, '_');
    lput(2, C_WHITE, &l);
    for (int r = 0; r < 4; r++) {
        char row[COLS];
        memset(row, ' ', COLS);
        for (int j = 0; j < g_nkeys; j++) {
            const grid_key_t* k = &g_keys[j];
            if (k->row != r) continue;
            if (k->label) memcpy(row + k->x, k->label, strlen(k->label));
            else row[k->x] = k->value;
            if (j == sel) { row[k->x - 1] = '['; row[k->x + key_len(k)] = ']'; }
        }
        memcpy(g_text[5 + r], row, COLS);
        g_color[5 + r] = C_WHITE;
    }
    sput(10, C_GREY, "D-PAD  MOVE      A  ADD LETTER");
    sput(11, C_GREY, "B  DELETE        START  SAVE");
    sput(H_RESULT, note_color, note ? note : "");
    present();
}

static void edit_name(void)
{
    char buf[13];
    int n = (int)strlen(g_me), sel = 0;
    const char* note = 0;
    uint16_t note_color = C_RED, prev = 0xFFFF;

    memcpy(buf, g_me, sizeof(buf));
    keys_build();
    for (;;) {
        buf[n] = '\0';
        show_name_editor(buf, sel, note, note_color);
        uint16_t p = 0;
        while (!p) { tick(); p = pad_pressed(&prev); wait_frames(1); }
        note = 0;
        char v = 0;
        if (p & PAD_LEFT) sel = key_move(sel, -1, 0);
        if (p & PAD_RIGHT) sel = key_move(sel, 1, 0);
        if (p & PAD_UP) sel = key_move(sel, 0, -1);
        if (p & PAD_DOWN) sel = key_move(sel, 0, 1);
        if (p & PAD_A) v = g_keys[sel].value;
        if (p & PAD_B) v = K_DEL;
        if (p & PAD_START) v = K_DONE;
        if (v == K_DEL) { if (n > 0) n--; continue; }
        if (v && v != K_DONE) { if (n < 12) buf[n++] = v; continue; }
        if (v != K_DONE) continue;

        char* t = buf;
        while (*t == ' ') t++;
        int tn = (int)strlen(t);
        while (tn > 0 && t[tn - 1] == ' ') t[--tn] = '\0';
        if (tn == 0) { note = "TYPE AT LEAST ONE LETTER"; n = 0; continue; }
        if (!set_name(t)) { note = "THE MODEM DID NOT TAKE THE NAME"; continue; }
        memmove(g_me, t, (size_t)tn + 1);
        return;
    }
}

/* ---- the menu: every action is an item (d-pad moves, A selects, B backs out) ---- */

typedef enum { IT_HERE, IT_OTHER, IT_FIND, IT_CALL, IT_RENAME, IT_HANGUP, IT_PEER, IT_STOP_FIND } item_kind_t;
typedef struct { uint8_t kind, arg, row; } item_t;

static item_t       g_items[NLC_MAX_PEERS * 2 + SB_MAX_PEERS + 4];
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

/* ---- the menu on a helper with peer links (sbc.h): a simple list until the UI redo ---- */

static bool helper_peers(void) { return g_helper && (sbc_helper_caps & SB_CAP_PEERS); }

static const char* peer_where(const sb_peer_t* p)
{
    static const char* const k[] = { "JOINING", "MENU", "PLAYING", "PLAYING", "AWAY", "LOST", "HUNG UP" };
    if (p->where == SB_W_MENU && p->i_ready && p->they_ready) return "START";
    if (p->where == SB_W_MENU && p->i_ready) return "READY";
    if (p->where == SB_W_MENU && p->they_ready) return "ASKS";
    return p->where < 7 ? k[p->where] : "?";
}

static bool peer_here_hs(const sb_peer_t* p) { return p->where == SB_W_MENU && p->game == P->match_id; }

static const sb_peer_t* hs_find(bool (*want)(const sb_peer_t*))
{
    for (int i = 0; g_hs_have && i < g_hs.n; i++)
        if (want(&g_hs.peer[i])) return &g_hs.peer[i];
    return 0;
}

static bool hs_i_ready(const sb_peer_t* p) { return p->i_ready; }
static bool hs_asks(const sb_peer_t* p) { return p->they_ready && peer_here_hs(p); }

static void lhelper_next(line_t* l)
{
    uint8_t f = g_hs.flags;
    const sb_peer_t* p;
    if ((p = hs_find(hs_i_ready))) { ls(l, "READY. WAITING FOR "); ls(l, p->name[0] ? p->name : "THEM"); }
    else if ((p = hs_find(hs_asks))) { ls(l, p->name[0] ? p->name : "A PLAYER"); ls(l, " WANTS TO PLAY: SELECT"); }
    else if (f & SB_F_FINDING) ls(l, "LOOKING FOR PLAYERS...");
    else if (f & SB_F_FIND_FOUND) ls(l, "CONNECTED TO A NEW PLAYER");
    else if (f & SB_F_FIND_KNOWN) ls(l, "FOUND SOMEONE YOU ARE ALREADY WITH");
    else if (f & SB_F_FIND_ERROR) ls(l, "COULD NOT REACH THE MATCHMAKER");
    else if (f & SB_F_FIND_NONE) ls(l, "NOBODY FOUND");
    else if (hs_find(peer_here_hs)) ls(l, "SELECT A PLAYER TO START A GAME");
    else if (g_hs_have && g_hs.n) ls(l, "SAME DISC AS A PLAYER TO START");
    else ls(l, "FIND PLAYERS TO CONNECT");
}

static void show_helper_screen(int sel)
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
    bool ready = hs_find(hs_i_ready) != 0;
    ls(&l, "PLAYER  "); ls(&l, g_me[0] ? g_me : "(NO NAME)"); lpad(&l, 30); ls(&l, ready ? "READY" : "HELPER");
    lput(r++, ready ? C_GREEN : C_WHITE, &l);
    sput(r++, C_GREY, "CONNECTED PLAYERS");
    int n = g_hs_have ? g_hs.n : 0, rows_left = H_STATUS - r - 3 - (P->n_direct > 0);
    for (int i = 0; i < n && i < rows_left; i++) {
        const sb_peer_t* p = &g_hs.peer[i];
        l.n = 0;
        ls(&l, "  "); ls(&l, p->name[0] ? p->name : "?"); lpad(&l, 15);
        line_t g = { .n = 0 };
        if (p->game) ltitle(&g, p->game);
        lsn(&l, g.b, g.n < 17 ? g.n : 17); lpad(&l, 33); ls(&l, peer_where(p));
        uint16_t c = p->where >= SB_W_LOST ? C_GREY : (peer_here_hs(p) && (p->they_ready || p->i_ready)) ? C_GREEN
                                                                                                         : C_WHITE;
        item_add(IT_PEER, i, r);
        lput(r++, c, &l);
    }
    if (!n) sput(r++, C_GREY, "  NOBODY YET");
    r++;
    if (g_hs.flags & SB_F_FINDING) { item_add(IT_STOP_FIND, 0, r); sput(r++, C_WHITE, "  STOP LOOKING"); }
    else { item_add(IT_FIND, 0, r); sput(r++, C_WHITE, "  FIND PLAYERS"); }
    if (P->n_direct) { item_add(IT_CALL, 0, r); sput(r++, C_WHITE, "  CALL AN ADDRESS"); }
    item_add(IT_RENAME, 0, r); sput(r++, C_WHITE, "  RENAME");

    if (sel >= 0 && sel < g_nitems) {
        g_text[g_items[sel].row][0] = '>';
        g_color[g_items[sel].row] = C_YELLOW;
    }
    l.n = 0;
    ls(&l, "  "); lhelper_next(&l);
    lput(H_STATUS, ready ? C_GREEN : C_YELLOW, &l);
    if (g_result[0]) sput(H_RESULT, C_RED, g_result);
    else if (g_note[0]) sput(H_RESULT, C_CYAN, g_note);
    else sput(H_RESULT, C_GREY, "UP/DOWN  MOVE    A  SELECT");
}

/* Ask the helper for the title of any peer disc we cannot name yet. */
static void learn_titles(void)
{
    for (int i = 0; i < g_hs.n; i++) {
        uint32_t id = g_hs.peer[i].game;
        bool known = !id || id == P->match_id;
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
    if (a == AGREE_OK) launch(master, master ? P->dial : P->wait, seed, name, true, false);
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
    ls(&l, "  STARTING WITH "); ls(&l, s->name[0] ? s->name : "PLAYER");
    lput(H_STATUS, C_CYAN, &l);
    present();
    const char* why = 0;
    if (s->game != P->match_id) why = "OTHER GAME";
    else if (!sbc_go(s->idx, s->game)) why = sbc_error == SB_E_NO_MATCH ? "IT WAS CANCELLED" : "NO ANSWER";
    else {
        if (saturn_io_get_state() != SATURN_IO_STATE_CONNECTED) saturn_io_online();
        bool master = s->master != 0;
        uint32_t seed = s->seed;
        char name[13];
        memcpy(name, s->name, sizeof(name));
        agree_t a = agree(&master, false, &seed, name, 0);
        if (a == AGREE_OK) launch(master, master ? P->dial : P->wait, seed, name, true, true);
        why = a == AGREE_OK ? "HANDOVER FAILED" : agree_name(a);
    }
    char msg[COLS + 1];
    set_result("COULD NOT START: ", why);
    memcpy(msg, g_result, sizeof(msg));
    g_helper = false;
    helper_redial();
    if (g_helper) memcpy(g_result, msg, sizeof(msg));
}

static void poll_helper(void)
{
    sb_start_t start;
    int r = sbc_poll(&g_hs, &start);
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
    if (a == AGREE_OK && !menu) { launch(master, number, seed, peer_name_buf, true, false); return; }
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
    if (helper_peers()) { if (!sbc_find(SB_ROLE_DIRECT, P->direct[c])) set_result("THE HELPER DID NOT TAKE IT", 0); }
    else connect_to(true, P->direct[c]);
}

static void peer_menu(const sb_peer_t* p)
{
    const char* labels[2];
    char title[COLS], note[COLS];
    int n = 0, play = -1;
    line_t l = { .n = 0 };
    ls(&l, p->name[0] ? p->name : "PLAYER"); ls(&l, "  "); ls(&l, peer_where(p));
    memcpy(title, l.b, (size_t)l.n);
    title[l.n < COLS ? l.n : COLS - 1] = '\0';
    l.n = 0;
    if (peer_here_hs(p)) {
        play = n;
        labels[n++] = p->i_ready ? "DO NOT START" : p->they_ready ? "START THIS GAME WITH THEM" : "PLAY THIS GAME WITH THEM";
        ls(&l, p->they_ready ? "  THEY CHOSE THIS GAME WITH YOU" : "  BOTH OF YOU CHOOSE TO START");
    } else if (p->where == SB_W_MENU && p->game) {
        ls(&l, "  SWAP TO "); ltitle(&l, p->game); ls(&l, " TO PLAY");
    } else {
        ls(&l, "  THEY ARE NOT IN THE SWITCHBOARD");
    }
    memcpy(note, l.b, (size_t)l.n);
    note[l.n < COLS ? l.n : COLS - 1] = '\0';
    labels[n++] = "HANG UP";
    int c = submenu(title, labels, n, note);
    if (c < 0) return;
    if (c != play) { if (!sbc_drop(p->idx)) set_result("THE HELPER DID NOT HANG UP", 0); return; }
    if (p->i_ready) { if (!sbc_unready()) set_result("THE HELPER DID NOT CANCEL", 0); return; }
    if (!sbc_ready(p->idx, P->match_id))
        set_result(sbc_error == SB_E_OTHER_GAME ? "THEY ARE IN ANOTHER GAME" :
                   sbc_error == SB_E_BUSY ? "A GAME IS ALREADY STARTING" :
                   sbc_error == SB_E_NO_PEER ? "THEY ARE NOT CONNECTED NOW" : "THE HELPER DID NOT TAKE READY", 0);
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
    case IT_PEER:
        if (g_hs_have && it->arg < g_hs.n) peer_menu(&g_hs.peer[it->arg]);
        break;
    case IT_STOP_FIND:
        if (!sbc_cancel_find()) set_result("THE HELPER DID NOT STOP", 0);
        break;
    case IT_FIND:
        if (helper_peers()) {
            if (!sbc_find(SB_ROLE_AUTO, 0)) set_result("THE HELPER DID NOT TAKE FIND", 0);
            break;
        }
        /* fall through */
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
        if (helper_peers()) show_helper_screen(-1); else show_menu_screen(-1);
        int here = here_count();
        sel = 0;
        for (int i = 0; i < g_nitems; i++)
            if ((here > had_here && g_items[i].kind == IT_HERE) ||
                (here <= had_here && g_items[i].kind == cur.kind && g_items[i].arg == cur.arg)) { sel = i; break; }
        had_here = here;
        cur = g_items[sel];
        if (helper_peers()) show_helper_screen(sel); else show_menu_screen(sel);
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

    vdp2_init();
    g_fps = (TVSTAT & 0x0001) ? 50 : 60;
    if (!payload_ok()) {
        sput(R_TITLE, C_RED, "SWITCHBOARD: NO PAYLOAD (RUN MKDISC.PY)");
        for (;;) tick();
    }
    sput(0, C_CYAN, "SWITCHBOARD");
    sput(H_STATUS, C_YELLOW, "  CHECKING THE MODEM");
    present();
    if (helper_boot()) {
        r_status = H_STATUS; r_result = H_RESULT; r_peer = H_STATUS - 1;
        g_pad_tick = true;
        switchboard();
    }
    if (!probe(&held)) legacy_menu();

    r_status = H_STATUS; r_result = H_RESULT; r_peer = H_STATUS - 1;
    g_pad_tick = true;
    if (!nlc_get_name(g_me)) g_me[0] = '\0';
    if (held) attach();
    switchboard();
}
