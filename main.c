/* front-door: replaces XBAND OS on an XBAND disc. Connects, agrees role/seed/names
 * with the peer front door, then leaves the machine as XBAND OS does and enters the game. */

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#include <saturn_io/at.h>
#include <saturn_io/net.h>
#include <saturn_base/font_8x8.h>

#include "xos_launch.h"

#define REG8(a)  (*(volatile uint8_t*)(a))
#define REG16(a) (*(volatile uint16_t*)(a))
#define VDP2_REG(off) REG16(0x25F80000u + (off))
#define VDP2_VRAM     ((volatile uint16_t*)0x25E00000u)
#define TVSTAT        VDP2_REG(0x04)

/* ---- payload appended by mkdisc.py (big-endian, layout shared with it) ---- */

typedef struct {
    char     magic[4];          /* "FDP1" */
    uint32_t game_id;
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
    if (memcmp(P->magic, "FDP1", 4) != 0) return false;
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

static uint32_t g_frames, g_fps = 60;
static bool g_last_vb;

static void tick(void)
{
    bool vb = (TVSTAT & 0x0008) != 0;
    if (vb && !g_last_vb) { g_frames++; present(); }
    g_last_vb = vb;
}

static bool before(uint32_t deadline) { return (int32_t)(g_frames - deadline) < 0; }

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

typedef struct {
    uint8_t  state;              /* 0 hello, 1 seen you, 2 seen you at >= 1 */
    uint8_t  master;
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
    out->game_id = get32(g_win + 8);
    out->seed = get32(g_win + 12);
    memcpy(out->name, g_win + 16, 12);
    out->name[12] = '\0';
    g_win_n = 0;
    return true;
}

typedef enum { AGREE_OK, AGREE_TIMEOUT, AGREE_XOS_PEER, AGREE_SAME_ROLE, AGREE_OTHER_GAME } agree_t;

enum { R_TITLE, R_GAME, R_BLANK1, R_OPT0, R_OPT1, R_OPT2, R_OPT3, R_OPT4, R_OPT5,
       R_BLANK2, R_STATUS, R_RESULT, R_PEER, R_LAST };

static agree_t agree(bool master, uint32_t* seed, char peer_name[13])
{
    peer_msg_t me = { .state = 0, .master = master ? 1 : 0, .game_id = P->game_id, .seed = *seed };
    peer_msg_t in;
    uint8_t buf[32];
    uint32_t deadline = g_frames + 25u * g_fps, next_tx = g_frames, linger_end = 0;
    bool done = false;

    memcpy(me.name, P->name, 12);
    g_win_n = 0;
    g_saw_ppp = false;
    sput(R_STATUS, C_YELLOW, "  AGREEING WITH PEER");

    for (;;) {
        tick();
        int n = saturn_io_read_raw(buf, sizeof(buf));
        for (int i = 0; i < n; i++) {
            if (!msg_feed(buf[i], &in)) continue;
            if (in.game_id != P->game_id) return AGREE_OTHER_GAME;
            if (in.master == me.master) return AGREE_SAME_ROLE;
            memcpy(peer_name, in.name, 13);
            if (in.master) *seed = in.seed;
            uint8_t want = (uint8_t)(in.state >= 1 ? 2 : 1);
            if (want > me.state) {
                me.state = want;
                msg_send(&me);
                next_tx = g_frames + g_fps / 2;
            } else if (done && in.state < 2) {
                msg_send(&me);   /* peer has not finished: answer, never initiate */
            }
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
    lput(R_STATUS, C_YELLOW, &l);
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

static void fail(const char* what, const char* why)
{
    line_t l = { .n = 0 };
    ls(&l, what); ls(&l, why);
    lput(R_RESULT, C_RED, &l);
    present();
}

static void launch(bool master, const char* number, uint32_t seed, const char* peer_name, bool online)
{
    line_t l = { .n = 0 };
    ls(&l, "PEER "); lsn(&l, peer_name, 12); ls(&l, "  SEED "); lx(&l, seed, 8);
    lput(R_PEER, C_GREEN, &l);
    l.n = 0;
    ls(&l, "  LAUNCHING "); lsn(&l, P->title, 26);
    lput(R_STATUS, C_CYAN, &l);
    present();
    wait_frames(2);

    if (master) {
        cat3(g_init, SATURN_IO_AT_DIAL_INIT, "", "");
        cat3(g_redial, SATURN_IO_AT_DIAL_PREFIX, number, "");
    } else {
        cat3(g_init, SATURN_IO_AT_WAIT_INIT, "DT", number);
    }

    static char local_name[13], remote_name[13];
    memcpy(local_name, P->name, 12);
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
    };
    if (online && saturn_io_handover() != SATURN_IO_OK) { fail("HANDOVER FAILED", ""); return; }
    (void)smpc_idle();
    xos_launch(&lp);
}

static void session(bool master, const char* number)
{
    saturn_io_config_t cfg = SATURN_IO_DEFAULTS;
    char peer_name[13] = "PEER";
    line_t l = { .n = 0 };

    sput(R_RESULT, C_GREY, "");
    sput(R_PEER, C_GREY, "");
    ls(&l, master ? "  DIAL " : "  WAIT "); ls(&l, number);
    lput(R_STATUS, C_YELLOW, &l);
    present();

    cfg.profile = SATURN_IO_PROFILE_XBAND;
    cfg.on_frame = on_frame;
    cfg.on_status = on_status;
    cfg.mode = master ? SATURN_IO_MODE_DIAL : SATURN_IO_MODE_ANSWER;
    cfg.dial_number = number;
    cfg.dial_timeout_secs = master ? 40 : 150;
    cfg.advanced.use_irq = false;
    if (saturn_io_init(&cfg) != SATURN_IO_OK) { fail("INIT FAILED", ""); return; }

    saturn_io_status_t st = saturn_io_connect();
    if (st != SATURN_IO_OK) {
        fail("NO CALL: ", saturn_io_status_name(st));
        saturn_io_shutdown();
        return;
    }
    sput(R_RESULT, C_GREEN, "CONNECTED");

    uint32_t seed = (g_frames * 2654435761u) ^ ((uint32_t)VDP2_REG(0x0A) << 16) ^ VDP2_REG(0x08);
    if (seed == 0) seed = 1;
    agree_t a = agree(master, &seed, peer_name);
    if (a != AGREE_OK) {
        fail("NO AGREEMENT: ", a == AGREE_XOS_PEER ? "PEER RUNS XBAND OS" :
                               a == AGREE_SAME_ROLE ? "SAME ROLE" :
                               a == AGREE_OTHER_GAME ? "OTHER GAME" : "TIMEOUT");
        saturn_io_disconnect();
        saturn_io_shutdown();
        return;
    }

    launch(master, number, seed, peer_name, true);
}

/* ---- menu ---- */

static const uint16_t k_direct_btn[4] = { PAD_C, PAD_X, PAD_Y, PAD_Z };
static const char*    k_direct_lbl[4] = { "C", "X", "Y", "Z" };

static void show_menu(void)
{
    line_t l = { .n = 0 };
    sput(R_TITLE, C_CYAN, "SATURN-IO FRONT DOOR");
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

int main(void)
{
    vdp2_init();
    g_fps = (TVSTAT & 0x0001) ? 50 : 60;
    if (!payload_ok()) {
        sput(R_TITLE, C_RED, "FRONT DOOR: NO PAYLOAD (RUN MKDISC.PY)");
        for (;;) tick();
    }
    show_menu();
    sput(R_STATUS, C_GREY, "  CHOOSE A ROLE");
    present();

    uint16_t prev = 0xFFFF;   /* ignore buttons already held at boot */
    for (;;) {
        tick();
        uint16_t now = pad_read();
        uint16_t pressed = (uint16_t)(now & ~prev);
        prev = now;
        if (pressed & PAD_A) session(true, P->dial);
        else if (pressed & PAD_B) session(false, P->wait);
        else if (pressed & PAD_START) launch(true, P->dial, 1, "NO CALL", false);   /* launch test */
        else for (int i = 0; i < P->n_direct; i++)
            if (pressed & k_direct_btn[i]) { session(true, P->direct[i]); break; }
        if (pressed) { prev = 0xFFFF; sput(R_STATUS, C_GREY, "  CHOOSE A ROLE"); }
        wait_frames(1);
    }
}
