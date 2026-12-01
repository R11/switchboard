/* satlaunch.c - the Satiator's SD card from a running disc: libsatiator's commands (public domain, James Laird-Wah)
 * with every CD block wait bounded, a scan of /online for a match id, and the mount; satboot.c does the boot. */
#include <stdint.h>
#include <string.h>
#include "satlaunch.h"

#define HIRQ    (*(volatile uint16_t *)0x25890008u)
#define CR(n)   (*(volatile uint16_t *)(0x25890018u + 4u * (n)))
#define DATA    (*(volatile uint32_t *)0x25818000u)
#define CMOK 0x0001
#define DRDY 0x0002
#define EHST 0x0080
#define EFLS 0x0200
#define MPED 0x0800
#define SPINS 3000000u
#define KNOCK_SPINS 600000u
#define E_TIMEOUT (-100)
#define AM_DIR 0x10

extern uint8_t __low_start[], __low_end[], __low_load[];

static int wait_bits(uint16_t bits, uint32_t spins)
{
    for (uint32_t i = 0; i < spins; i++)
        if (HIRQ & bits) return 0;
    return -1;
}

static int cmd(uint16_t a, uint16_t b, uint16_t c, uint16_t d, uint16_t wait, uint32_t spins)
{
    HIRQ = (uint16_t)~(CMOK | wait);
    CR(0) = a; CR(1) = b; CR(2) = c; CR(3) = d;
    if (wait_bits(CMOK, SPINS)) return -1;
    return wait ? wait_bits(wait, spins) : 0;
}

static void cd_mode(void) { (void)cmd(0x9300, 0x0001, 0, 0, MPED, SPINS); }

/* The Satiator's result of the last call: 0 ok, -FRESULT, or E_TIMEOUT. *len: its length word. */
static int status(uint32_t* len)
{
    if (cmd(0x9000, 0, 0, 0, 0, SPINS)) return E_TIMEOUT;
    if (len) *len = ((uint32_t)CR(2) << 16) | CR(3);
    return -(int)(CR(0) >> 8);
}

static int call(uint8_t op, uint8_t fd, uint16_t flags, uint32_t len, uint32_t* out)
{
    if (cmd((uint16_t)((op << 8) | fd), flags, (uint16_t)(len >> 16), (uint16_t)len, MPED, SPINS)) return E_TIMEOUT;
    return status(out);
}

static int buf_write(const char* s, int len)
{
    uint32_t w, n = ((uint32_t)len + 3u) / 4u;
    if (cmd(0x9100, 0, 0, (uint16_t)len, EHST, SPINS) || CR(0) || wait_bits(DRDY, SPINS)) return E_TIMEOUT;
    for (uint32_t i = 0; i < n; i++) {
        w = 0;
        for (int k = 0; k < 4; k++) w = (w << 8) | (i * 4u + (uint32_t)k < (uint32_t)len ? (uint8_t)s[i * 4 + k] : 0);
        DATA = w;
    }
    DATA = 0; DATA = 0;
    return 0;
}

static int buf_read(void* out, uint32_t len)
{
    uint32_t* p = out;
    if (cmd(0x9200, 0, 0, (uint16_t)len, EHST, SPINS) || CR(0) || wait_bits(DRDY, SPINS)) return E_TIMEOUT;
    for (uint32_t n = (len + 3u) / 4u; n; n--) *p++ = DATA;
    return 0;
}

static int str_call(uint8_t op, const char* s, uint16_t flags, uint32_t* out)
{
    int len = (int)strlen(s);
    if (buf_write(s, len)) return E_TIMEOUT;
    return call(op, 0, flags, (uint32_t)len, out);
}

/* From a running disc the Satiator is in CD-ROM mode, where 9300 never raises MPED on real hardware: knock with
 * E000 alone. 9300 only leaves API mode, so a failed knock sends it bounded. */
static int api(void)
{
    if (cmd(0xE000, 0x0000, 0x00C1, 0x05E7, EFLS, SPINS)) { (void)cmd(0x9300, 0x0001, 0, 0, MPED, KNOCK_SPINS); return 0; }
    if (cmd(0x0100, 0, 0, 0, 0, SPINS) || (CR(2) & 0xFF) != 2) { cd_mode(); return 0; }
    return 1;
}

int sat_present(void)
{
    int ok = api();
    if (ok) cd_mode();
    return ok;
}

/* ---- the SD card: one open directory at a time ---- */

static uint32_t g_sec[512];              /* one 2048-byte sector, word aligned for buf_read */
static int      g_sec_fd = -1;
static uint32_t g_sec_lba = 0xFFFFFFFFu;

static int s_open(const char* path)
{
    uint32_t h;
    int r = str_call(0xA0, path, 0x01, &h);
    return r ? r : (int)(h & 0xFF);
}

static void s_close(int fd) { (void)call(0xA1, (uint8_t)fd, 0, 0, 0); if (fd == g_sec_fd) g_sec_fd = -1; }

static int s_read(int fd, uint32_t off, void* buf, uint32_t n)
{
    uint32_t got;
    int r = call(0xA2, (uint8_t)fd, 0, off, 0);
    if (r) return r;
    if ((r = call(0xA3, (uint8_t)fd, 0, n, &got))) return r;
    if (got > n) got = n;
    return buf_read(buf, got) ? E_TIMEOUT : (int)got;
}

/* readdir: the next name (NUL-terminated, cut to `max`) and whether it is a directory; 0 at the end. */
static int s_next(char* name, int max, int* is_dir)
{
    uint32_t st[(9 + 64 + 3) / 4], len;
    int r = call(0xAB, 0, 0, 0, &len);
    if (r || len <= 9) return 0;
    if (len > sizeof(st)) len = sizeof(st);
    if (buf_read(st, len)) return 0;
    const uint8_t* b = (const uint8_t*)st;
    int n = (int)len - 9;
    if (n >= max) n = max - 1;
    memcpy(name, b + 9, (size_t)n);
    name[n] = '\0';
    *is_dir = (b[8] & AM_DIR) != 0;
    return 1;
}

static char lower(char c) { return c >= 'A' && c <= 'Z' ? (char)(c + 32) : c; }

static int ends_ci(const char* s, const char* tail)
{
    int a = (int)strlen(s), b = (int)strlen(tail);
    if (a < b) return 0;
    for (int i = 0; i < b; i++) if (lower(s[a - b + i]) != lower(tail[i])) return 0;
    return 1;
}

static void join(char* out, int max, const char* a, const char* b)
{
    int n = 0;
    while (*a && n < max - 1) out[n++] = *a++;
    if (n < max - 1) out[n++] = '/';
    while (*b && n < max - 1) out[n++] = *b++;
    out[n] = '\0';
}

/* ---- the image: its Track 01 (MODE1, 2352 or 2048 bytes a sector) as ISO 9660 ---- */

typedef struct { int fd; uint32_t secsize; } img_t;

static const uint8_t* sector(const img_t* im, uint32_t lba)
{
    if (g_sec_fd == im->fd && g_sec_lba == lba) return (const uint8_t*)g_sec;
    g_sec_fd = -1;
    if (s_read(im->fd, lba * im->secsize + (im->secsize == 2352u ? 16u : 0u), g_sec, 2048) != 2048) return 0;
    g_sec_fd = im->fd;
    g_sec_lba = lba;
    return (const uint8_t*)g_sec;
}

static uint32_t le32(const uint8_t* p) { return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24; }
static uint32_t be32(const uint8_t* p) { return (uint32_t)p[0] << 24 | p[1] << 16 | p[2] << 8 | p[3]; }

static int iso_find(const img_t* im, uint32_t lba, uint32_t size, const char* want, uint32_t* out_lba,
                    uint32_t* out_size)
{
    int wl = (int)strlen(want);
    for (uint32_t k = 0; k * 2048u < size && k < 16; k++) {
        const uint8_t* s = sector(im, lba + k);
        if (!s) return 0;
        for (int off = 0; off + 34 <= 2048 && s[off];) {
            int n = s[off + 32];
            const char* nm = (const char*)s + off + 33;
            int m = 0;
            while (m < n && nm[m] != ';') m++;
            if (m == wl) {
                int i = 0;
                while (i < wl && lower(nm[i]) == lower(want[i])) i++;
                if (i == wl) { *out_lba = le32(s + off + 2); *out_size = le32(s + off + 10); return 1; }
            }
            off += s[off];
        }
    }
    return 0;
}

static int read_bytes(const img_t* im, uint32_t lba, uint32_t at, uint8_t* out, uint32_t n)
{
    while (n) {
        const uint8_t* s = sector(im, lba + at / 2048u);
        if (!s) return 0;
        uint32_t o = at % 2048u, k = 2048u - o < n ? 2048u - o : n;
        memcpy(out, s + o, k);
        out += k; at += k; n -= k;
    }
    return 1;
}

#define PAYLOAD_LEN 216u
static uint32_t pad4(uint32_t v) { return (v + 3u) & ~3u; }

/* mkdisc.py's payload in XBAND.BIN ("FDPn", its lib, IP and kernel sizes ending at the file's end): its match id. */
static uint32_t payload_match(const img_t* im, uint32_t lba, uint32_t size)
{
    static uint8_t win[3 + 2048];
    uint8_t pl[PAYLOAD_LEN];
    int nc = 0;
    for (uint32_t k = 0; k * 2048u < size; k++) {
        const uint8_t* s = sector(im, lba + k);
        if (!s) return 0;
        uint32_t valid = size - k * 2048u < 2048u ? size - k * 2048u : 2048u;
        memcpy(win + nc, s, valid);
        int wn = nc + (int)valid;
        for (int i = 0; i + 4 <= wn; i++) {
            if (win[i] != 'F' || win[i + 1] != 'D' || win[i + 2] != 'P') continue;
            uint8_t v = win[i + 3];
            if (v != '2' && v != '3' && v != '4') continue;
            uint32_t extra = v == '2' ? 0 : v == '3' ? 4 : 24, at = k * 2048u - (uint32_t)nc + (uint32_t)i;
            if (at + PAYLOAD_LEN + extra > size || !read_bytes(im, lba, at, pl, PAYLOAD_LEN)) continue;
            if (be32(pl + 8) && at + PAYLOAD_LEN + extra + pad4(be32(pl + 204)) + pad4(be32(pl + 208)) +
                pad4(be32(pl + 212)) == size)
                return be32(pl + 8);
        }
        nc = wn < 3 ? wn : 3;
        memmove(win, win + wn - nc, (size_t)nc);
    }
    return 0;
}

/* The cue's first FILE, when its first TRACK is MODE1 (2352 or 2048). */
static int cue_bin(const char* cue, char* bin, int max, uint32_t* secsize)
{
    static char text[2048 + 4];
    int fd = s_open(cue);
    if (fd < 0) return 0;
    int n = s_read(fd, 0, (uint32_t*)(void*)text, 2048);
    s_close(fd);
    if (n <= 0) return 0;
    text[n] = '\0';
    const char* f = strstr(text, "FILE \"");
    const char* t = strstr(text, "TRACK 01 MODE1/");
    if (!f || !t) return 0;
    f += 6;
    int k = 0;
    while (f[k] && f[k] != '"' && k < max - 1) { bin[k] = f[k]; k++; }
    bin[k] = '\0';
    *secsize = t[15] == '2' && t[16] == '3' ? 2352u : 2048u;
    return k > 0;
}

/* This folder's image's match id, or 0. */
static uint32_t folder_match(const char* dir)
{
    char name[64], cue[SAT_DIR_MAX + 64], bin[64], path[SAT_DIR_MAX + 64];
    int is_dir, found = 0;
    uint32_t secsize, rl, rs, xl, xs, fl, fs, match = 0;
    if (str_call(0xAA, dir, 0, 0)) return 0;
    while (s_next(name, sizeof(name), &is_dir))
        if (!is_dir && ends_ci(name, ".cue")) { found = 1; break; }
    if (!found) return 0;
    join(cue, sizeof(cue), dir, name);
    if (!cue_bin(cue, bin, sizeof(bin), &secsize)) return 0;
    join(path, sizeof(path), dir, bin);
    img_t im = { s_open(path), secsize };
    if (im.fd < 0) return 0;
    const uint8_t* pvd = sector(&im, 16);
    if (pvd && pvd[0] == 1 && !memcmp(pvd + 1, "CD001", 5)) {
        rl = le32(pvd + 158);
        rs = le32(pvd + 166);
        if (iso_find(&im, rl, rs, "XBAND", &xl, &xs) && iso_find(&im, xl, xs, "XBAND.BIN", &fl, &fs))
            match = payload_match(&im, fl, fs);
    }
    s_close(im.fd);
    return match;
}

#define MAX_DIRS 32

int sat_find(uint32_t game, char dir[SAT_DIR_MAX], uint32_t own_game, char own[SAT_DIR_MAX])
{
    static char names[MAX_DIRS][SAT_DIR_MAX - 8];
    char name[SAT_DIR_MAX], path[SAT_DIR_MAX + 8];
    int n = 0, is_dir, found = 0;
    dir[0] = own[0] = '\0';
    if (!api()) return -1;
    if (str_call(0xAA, "/online", 0, 0)) { cd_mode(); return 0; }
    while (n < MAX_DIRS && s_next(name, sizeof(name), &is_dir))
        if (is_dir && name[0] != '.' && strlen(name) < sizeof(names[0])) strcpy(names[n++], name);
    for (int i = 0; i < n && !(found && (own[0] || !own_game)); i++) {
        join(path, sizeof(path), "/online", names[i]);
        uint32_t m = folder_match(path);
        if (m && m == game && !found) { strcpy(dir, path); found = 1; }
        if (m && m == own_game && !own[0]) strcpy(own, path);
    }
    cd_mode();
    return found;
}

static int present_disc(void)
{
    if (cmd(0x0000, 0, 0, 0, 0, SPINS)) return 0;
    uint8_t st = (uint8_t)((CR(0) >> 8) & 0x0F);
    return st != 0x00 && st != 0x06 && st != 0x07;
}

int sat_mount(const char* dir)
{
    uint32_t i;
    int r;
    if (!api()) return -1;
    (void)cmd(0x0400, 0x0001, 0x0000, 0x040F, 0, SPINS);          /* stop the emulated drive */
    if ((r = str_call(0xAC, dir, 0, 0))) { cd_mode(); return -2; }
    if ((r = str_call(0xAD, "out.desc", 0, 0))) { cd_mode(); return -3; }
    for (i = 0; i < 100000u && present_disc(); i++) {}          /* the emulated lid opens ... */
    for (i = 0; i < 100000u && !present_disc(); i++) {}         /* ... and shuts on the new image */
    if (!present_disc()) { cd_mode(); return -4; }
    if (cmd(0x9300, 0x0001, 0, 0, MPED, SPINS)) return -5;
    return 0;
}

#define SMPC_SR   (*(volatile uint8_t *)0x20100061u)
#define SMPC_SF   (*(volatile uint8_t *)0x20100063u)
#define SMPC_COM  (*(volatile uint8_t *)0x2010001Fu)
#define SMPC_IREG(n) (*(volatile uint8_t *)(0x20100001u + 2u * (n)))
#define SMPC_OREG(n) (*(volatile uint8_t *)(0x20100021u + 2u * (n)))
#define SCU_IST   (*(volatile uint32_t *)0x25FE00A4u)

/* No INTBACK left half done (peripheral data waiting: break it) and no SMPC interrupt pending: the next disc's LOADER
 * reads the pad through its own INTBACK and boots the game alone on what it takes for a held button. */
static void smpc_quiet(void)
{
    uint32_t i;
    for (i = 0; i < SPINS && (SMPC_SF & 1); i++) {}
    if (SMPC_SR & 0x20) {
        SMPC_IREG(0) = 0x40;
        for (i = 0; i < SPINS && (SMPC_SF & 1); i++) {}
    }
    SCU_IST = ~0x80u;
}

static uint8_t area_code(void)
{
    uint32_t i;
    smpc_quiet();
    SMPC_IREG(0) = 0x01; SMPC_IREG(1) = 0x00; SMPC_IREG(2) = 0xF0;
    SMPC_SF = 1;
    SMPC_COM = 0x10;                                                    /* INTBACK, status only */
    for (i = 0; i < SPINS && (SMPC_SF & 1); i++) {}
    uint8_t a = SMPC_OREG(9);
    smpc_quiet();
    return a;
}

/* Calls fn(arg) on a stack in low work RAM: the BIOS boot writes the target's IP over high RAM from 0x06002000. */
static int call_low(int (*fn)(uint32_t), uint32_t arg, uint32_t sp)
{
    int r;
    __asm__ volatile("mov r15,r8\n\tmov %2,r15\n\tmov %3,r4\n\tjsr @%1\n\tnop\n\tmov r8,r15\n\tmov r0,%0"
                     : "=r"(r) : "r"(fn), "r"(sp), "r"(arg)
                     : "r0", "r1", "r2", "r3", "r4", "r5", "r6", "r7", "r8", "pr", "macl", "mach", "t", "memory");
    return r;
}

int sat_launch(const char* dir)
{
    uint8_t area = area_code();
    int r = sat_mount(dir);
    if (r) return r;
    uint8_t* d = __low_start;
    const uint8_t* s = __low_load;
    while (d < __low_end) *d++ = *s++;
    *(volatile uint8_t*)0xFFFFFE92u |= 0x10;                     /* purge the cache: the code was just written */
    return call_low(sat_boot, area, 0x00300000u);
}
