/* probe.c - a running disc asks the Satiator to emulate another image on the SD card and boots it,
 * without the Satiator menu: libsatiator's knock and s_emulate with bounded waits, then boot.c from low RAM. */
#include <stdint.h>
#include "probe.h"

#ifndef TARGET_DIR
#define TARGET_DIR "/online/SBLINK"
#endif
#define DESC "out.desc"

#define HIRQ    (*(volatile uint16_t *)0x25890008u)
#define CR(n)   (*(volatile uint16_t *)(0x25890018u + 4u * (n)))
#define DATA    (*(volatile uint32_t *)0x25818000u)
#define CMOK 0x0001
#define DRDY 0x0002
#define EHST 0x0080
#define EFLS 0x0200
#define MPED 0x0800
#define SPINS 3000000u

extern uint8_t __low_start[], __low_end[], __low_load[];

static void step(uint32_t s, int32_t v) { RES->step = s; RES->val = v; probe_colour(s); }
static void fail(uint32_t s, int32_t v) { step(s, v); for (;;) {} }

static int cmd(uint16_t a, uint16_t b, uint16_t c, uint16_t d, uint16_t wait)
{
    uint32_t i;
    HIRQ = (uint16_t)~(CMOK | wait);
    CR(0) = a; CR(1) = b; CR(2) = c; CR(3) = d;
    for (i = 0; i < SPINS && !(HIRQ & CMOK); i++) {}
    if (!(HIRQ & CMOK)) return -1;
    for (i = 0; wait && i < SPINS && !(HIRQ & wait); i++) {}
    return wait && !(HIRQ & wait) ? -1 : 0;
}

static int slen(const char *s) { int n = 0; while (s[n]) n++; return n; }

static int buffer_write(const char *s, int len)
{
    uint32_t w[64], i, n = (uint32_t)(len + 3) / 4;
    uint8_t *b = (uint8_t *)w;
    for (i = 0; i < n * 4; i++) b[i] = i < (uint32_t)len ? (uint8_t)s[i] : 0;
    if (cmd(0x9100, 0, 0, (uint16_t)len, EHST) || CR(0)) return -1;
    for (i = 0; i < SPINS && !(HIRQ & DRDY); i++) {}
    if (!(HIRQ & DRDY)) return -1;
    for (i = 0; i < n; i++) DATA = w[i];
    DATA = 0; DATA = 0;
    return 0;
}

/* FRESULT of a call whose argument is a string, or -1 when the device never answered. */
static int call(uint8_t op, const char *arg)
{
    int len = slen(arg);
    if (buffer_write(arg, len) || cmd((uint16_t)(op << 8), 0, 0, (uint16_t)len, MPED)) return -1;
    if (cmd(0x9000, 0, 0, 0, 0)) return -1;
    return CR(0) >> 8;
}

static int present(void)
{
    uint8_t st;
    if (cmd(0x0000, 0, 0, 0, 0)) return 0;
    st = (uint8_t)((CR(0) >> 8) & 0x0F);
    return st != 0x00 && st != 0x06 && st != 0x07;
}

static void delay(uint32_t n) { volatile uint32_t i; for (i = 0; i < n; i++) {} }

int main(void)
{
    uint32_t i;
    uint8_t *d = __low_start;
    const uint8_t *s = __low_load;
    int r;

    RES->magic = RES_MAGIC;
    RES->boot_calls = RES->lid_polls = 0;
    step(0x01, 0);
    delay(2000000);

    if (cmd(0x9300, 0x0001, 0, 0, MPED)) fail(0xA1, 0);
    if (cmd(0xE000, 0x0000, 0x00C1, 0x05E7, EFLS)) { (void)cmd(0x9300, 1, 0, 0, MPED); fail(0xA2, 0); }
    if (cmd(0x0100, 0, 0, 0, 0) || (CR(2) & 0xFF) != 2) { (void)cmd(0x9300, 1, 0, 0, MPED); fail(0xA3, CR(2)); }
    (void)cmd(0x0400, 0x0001, 0x0000, 0x040F, 0);
    step(0x02, 0);

    if ((r = call(0xAC, TARGET_DIR))) fail(0xA4, r);
    if ((r = call(0xAD, DESC))) fail(0xA5, r);
    step(0x03, 0);

    for (i = 0; i < 100000u && present(); i++) RES->lid_polls++;
    for (i = 0; i < 100000u && !present(); i++) RES->lid_polls++;
    if (!present()) fail(0xA6, (int32_t)RES->lid_polls);
    if (cmd(0x9300, 0x0001, 0, 0, MPED)) fail(0xA7, 0);
    step(0x04, 0);

#ifdef NAIVE
    probe_boot();
#else
    while (d < __low_end) *d++ = *s++;
    *(volatile uint8_t *)0xFFFFFE92u |= 0x10;   /* purge the cache: the code was just written */
    __asm__ volatile("mov %0, r15\n\tjmp @%1\n\tnop" : : "r"(0x00300000u), "r"(probe_boot));
#endif
    for (;;) {}
}
