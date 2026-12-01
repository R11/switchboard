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
    return s >= 0xE0 ? RGB(14, 0, 0) : s >= 0x20 ? RGB(31, 31, 31) : RGB(16, 16, 16);
}

/* The whole screen in the step's colour (VDP2 back screen, one RGB555 per line, layers off). Waits and failures
 * also get white stripes = the code's last digit and yellow stripes = val (1..7) in the bottom half. */
static inline void probe_colour(uint32_t s, int32_t val)
{
    volatile uint16_t *line = (volatile uint16_t *)0x25E7F000u;
    uint16_t c = probe_rgb(s);
    int marks = s >= 0x10 && s < 0x20 ? 1 : s >= 0xA0;
    uint32_t digit = s & 0xF, v = val > 0 && val <= 7 ? (uint32_t)val : 0, i;
    for (i = 0; i < 256; i++) {
        uint16_t p = c;
        if (marks && i >= 112) {
            uint32_t k = (i - 120) / 8, on = (i - 120) % 8 < 5;
            p = 0;
            if (i >= 120 && k < digit && on) p = 0x7FFF;
            else if (i >= 120 + 8 * digit + 16 && on && (i - 136 - 8 * digit) / 8 < v) p = RGB(31, 31, 0);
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
