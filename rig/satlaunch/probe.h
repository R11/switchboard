#ifndef PROBE_H
#define PROBE_H
#include <stdint.h>

/* Read by run.py; low RAM below the boot code, above the IP buffer. */
typedef struct {
    uint32_t magic, step;
    int32_t val;
    uint32_t boot_calls, lid_polls;
    uint8_t ip[16];
    uint32_t dmg_lo, dmg_hi;   /* CANARY: 0x06004000-0x0600FFFF words the BIOS changed before its last return */
    uint16_t hirq, cr[4];      /* the CD block's registers when the last command failed */
    uint16_t idle_polls;       /* C: GET_STATUS polls until the drive was idle (0xFFFF: never) */
    uint32_t spins;            /* the last command's polls of HIRQ */
    int32_t auth;              /* the disc authentication's result, as step 20 shows it */
    uint32_t sub;
} probe_res_t;
#define RES ((volatile probe_res_t *)0x002EF000u)
#define RES_MAGIC 0x534C4E43u

#define RGB(r, g, b) (uint16_t)((b) << 10 | (g) << 5 | (r))

static inline uint16_t probe_rgb(uint32_t s)
{
    switch (s) {
    case 0x01: return RGB(0, 0, 31);    case 0x02: return RGB(0, 31, 31);   case 0x03: return RGB(31, 31, 0);
    case 0x04: return RGB(0, 31, 0);
    case 0xA1: return RGB(31, 0, 0);    case 0xA2: return RGB(31, 0, 31);   case 0xA3: return RGB(31, 16, 0);
    case 0xA4: return RGB(31, 16, 24);  case 0xA5: return RGB(16, 8, 0);    case 0xA6: return RGB(12, 0, 24);
    case 0xA7: return 0;                case 0xA8: return RGB(0, 16, 16);
    }
    return s >= 0x20 && s < 0xE0 ? RGB(31, 31, 31) : RGB(16, 16, 16);
}

static inline uint32_t probe_mag(int32_t v) { return (uint32_t)(v < 0 ? -v : v) > 7 ? 7 : (uint32_t)(v < 0 ? -v : v); }

/* The step's colour on the VDP2 back screen, one RGB555 per line, layers off. Waits, failures and 20 keep only the top
 * quarter and count below it: white = the code's last digit, yellow = val (magenta when negative, 7 = 7+), cyan = sub. */
static inline void probe_colour(uint32_t s, int32_t val, uint32_t sub)
{
    volatile uint16_t *line = (volatile uint16_t *)0x25E7F000u;
    uint16_t c = probe_rgb(s), vc = val < 0 ? RGB(31, 0, 31) : RGB(31, 31, 0);
    int marks = (s >= 0x10 && s < 0x20) || s >= 0xA0 || s == 0x20;
    uint32_t n[3], col[3], i, g, y;
    n[0] = s == 0x20 ? 0 : s & 0xF; n[1] = probe_mag(val); n[2] = sub > 7 ? 7 : sub;
    col[0] = 0x7FFF; col[1] = vc; col[2] = RGB(0, 31, 31);
    for (i = 0; i < 256; i++) {
        uint16_t p = c;
        if (marks && i < 64 && s >= 0xE0) p = (i / 8) & 1 ? RGB(31, 31, 0) : RGB(0, 0, 31);
        if (marks && i >= 64) {
            p = 0;
            for (g = 0, y = 72; g < 3; y += 8 * n[g] + 16, g++)
                if (i >= y && i < y + 8 * n[g] && (i - y) % 8 < 5) p = (uint16_t)col[g];
        }
        line[i] = p;
    }
    *(volatile uint16_t *)0x25F800ACu = 0x8003;   /* per-line back colour from VRAM 0x7F000 */
    *(volatile uint16_t *)0x25F800AEu = 0xF800;
    *(volatile uint16_t *)0x25F80020u = 0;
    *(volatile uint16_t *)0x25F80000u |= 0x8000;
}

void probe_boot(void);
#endif
