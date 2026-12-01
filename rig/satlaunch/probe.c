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

/* VARIANT: A bounded waits; B libsatiator-exact (each command masked, unbounded); C as B with the drive stopped and
 * idle first; D as B without the first 9300 knock (real hardware: no MPED for it from a running disc); E-G as D;
 * H adapted from Aether's lseq.c/igrstub.c (Copyright (c) 2026 Farkus, BSD-3-Clause, docs/licences.md). */
#if defined(VARIANT_E) || defined(VARIANT_F) || defined(VARIANT_G) || defined(VARIANT_H)
#define NO_FIRST_9300
#endif
#if defined(VARIANT_H)
#define LIMIT 20000000u
#define MASKED 1
#elif defined(VARIANT_B) || defined(VARIANT_C) || defined(VARIANT_D) || defined(NO_FIRST_9300)
#define LIMIT 0u
#define MASKED 1
#else
#define LIMIT SPINS
#define MASKED 0
#endif

static void step(uint32_t s, int32_t v) { RES->step = s; RES->val = v; probe_colour(s, v, 0); }
static void fail(uint32_t s, int32_t v) { step(s, v); for (;;) {} }
static int cmd(uint16_t a, uint16_t b, uint16_t c, uint16_t d, uint16_t wait);
/* The screen first: in B-D the way back to CD-ROM mode may never return. */
static void fail_api(uint32_t s, int32_t v) { step(s, v); (void)cmd(0x9300, 1, 0, 0, MPED); for (;;) {} }

static int poll(uint16_t bits)
{
    uint32_t i;
    for (i = 0; !(HIRQ & bits); i++)
        if (LIMIT && i >= LIMIT) { RES->spins = i; return -1; }
    RES->spins = i;
    return 0;
}

/* 0, 1 when the CD block never took the command (no CMOK), 2 when it never raised `wait`. */
static int cmd(uint16_t a, uint16_t b, uint16_t c, uint16_t d, uint16_t wait)
{
    uint32_t sr = 0;
    int r;
    if (MASKED) { __asm__ volatile("stc sr, %0" : "=r"(sr)); __asm__ volatile("ldc %0, sr" : : "r"(sr | 0xF0)); }
    HIRQ = (uint16_t)~(CMOK | wait);
    CR(0) = a; CR(1) = b; CR(2) = c; CR(3) = d;
    r = poll(CMOK) ? 1 : wait && poll(wait) ? 2 : 0;
    if (MASKED) __asm__ volatile("ldc %0, sr" : : "r"(sr));
    if (r) { RES->hirq = HIRQ; RES->cr[0] = CR(0); RES->cr[1] = CR(1); RES->cr[2] = CR(2); RES->cr[3] = CR(3); }
    return r;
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
#ifdef VARIANT_H
    RES->cr[1] = CR(1); RES->cr[2] = CR(2); RES->cr[3] = CR(3);   /* all four read, as libsatiator's get_stat */
#endif
    return CR(0) >> 8;
}

#ifndef VARIANT_H
static int present(void)
{
    uint8_t st;
    if (cmd(0x0000, 0, 0, 0, 0)) return 0;
    st = (uint8_t)((CR(0) >> 8) & 0x0F);
    return st != 0x00 && st != 0x06 && st != 0x07;
}
#endif

static void delay(uint32_t n) { volatile uint32_t i; for (i = 0; i < n; i++) {} }

#ifdef VARIANT_H
#define TVSTAT (*(volatile uint16_t *)0x25F80004u)
#define ESEL 0x0040

static void vblank(void)
{
    uint32_t i;
    for (i = 0; i < 1000000u && (TVSTAT & 8); i++) {}
    for (i = 0; i < 1000000u && !(TVSTAT & 8); i++) {}
}

static int present_st(uint8_t s) { s &= 0x0F; return s != 0x06 && s != 0x07; }

/* The CD block's periodic report in CR1 (no command pending): -1 none yet, else whether a disc is in. */
static int peri_present(void)
{
    uint8_t s;
#ifdef RIG_LID
    if (cmd(0x0000, 0, 0, 0, 0)) return -1;   /* the rig's fake Satiator moves its lid only on status commands */
    return present_st((uint8_t)(CR(0) >> 8));
#endif
    if (!(HIRQ & CMOK)) return -1;
    s = (uint8_t)(CR(0) >> 8);
    RES->cr[1] = CR(1); RES->cr[2] = CR(2); RES->cr[3] = CR(3);   /* CR4 read: the block may post the next report */
    if (s == 0xFF || !(s & 0x20)) return -1;
    return present_st(s);
}

static int wait_present(int want)
{
    uint32_t f;
    for (f = 0; peri_present() != want; f++) {
        if (f > 600u) return -1;
        vblank();
        RES->lid_polls++;
    }
    return 0;
}

/* What the game left running, stopped before the knock: pending command, file, transfer, play, selectors. */
static void quiesce(void)
{
    uint32_t i;
    for (i = 0; i < 10u && !(HIRQ & CMOK); i++) vblank();
    (void)cmd(0x7500, 0, 0, 0, EFLS);
    (void)cmd(0x0600, 0, 0, 0, 0);
    (void)cmd(0x11FF, 0xFFFF, 0x00FF, 0xFFFF, 0);
    (void)cmd(0x48FC, 0, 0, 0, ESEL);
}

/* BIOS interrupt services: every vector back to the BIOS default, as the Satiator menu does before a launch. */
static void reset_interrupts(void)
{
    void (*setuint)(uint32_t, void *) = *(void (**)(uint32_t, void *))0x06000300u;
    void (*setsint)(uint32_t, void *) = *(void (**)(uint32_t, void *))0x06000310u;
    void (*chgscuim)(uint32_t, uint32_t) = *(void (**)(uint32_t, uint32_t))0x06000344u;
    uint32_t i;
    for (i = 0; i < 0x80u; i++) setsint(i, 0);
    for (i = 0x40; i < 0x60u; i++) if (i != 0x4E && i != 0x4F) setuint(i, 0);
    chgscuim(0, 0);
    chgscuim(0xFFFFFFFFu, 0xFFFFFFFFu);
    *(volatile uint8_t *)0xFFFFFE10u = 0x01;   /* FRT TIER: interrupts off (bit 0 reads 1) */
}
#endif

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

#ifdef VARIANT_C
    step(0x14, 0);
    (void)cmd(0x0400, 0x0001, 0x0000, 0x040F, 0);
    for (i = 0; i < 100000u; i++) {
        if (cmd(0x0000, 0, 0, 0, 0)) continue;
        r = (CR(0) >> 8) & 0x0F;
        if (r == 0x01 || r == 0x02) break;
    }
    RES->idle_polls = (uint16_t)(i < 0xFFFFu ? i : 0xFFFFu);
#endif
#ifdef VARIANT_H
    step(0x15, 0);
    quiesce();
#endif
#if !defined(VARIANT_D) && !defined(NO_FIRST_9300)
    step(0x11, 0);
    if ((r = cmd(0x9300, 0x0001, 0, 0, MPED))) fail(0xA1, r);
#endif
    step(0x12, 0);
    if ((r = cmd(0xE000, 0x0000, 0x00C1, 0x05E7, EFLS))) fail_api(0xA2, r);
    step(0x13, 0);
    if ((r = cmd(0x0100, 0, 0, 0, 0))) fail_api(0xA3, r);
    if ((CR(2) & 0xFF) != 2) fail_api(0xA8, CR(2) & 0xFF);
    (void)cmd(0x0400, 0x0001, 0x0000, 0x040F, 0);
    step(0x02, 0);

    if ((r = call(0xAC, TARGET_DIR))) fail(0xA4, r);
#ifdef VARIANT_H
    (void)i;
    reset_interrupts();
    if ((r = call(0xAD, DESC))) { (void)call(0xAD, ""); fail(0xA5, r); }
    step(0x03, 0);
    if (wait_present(0)) { (void)call(0xAD, ""); fail(0xA6, 1); }
    if (wait_present(1)) { (void)call(0xAD, ""); fail(0xA6, 2); }
#else
    if ((r = call(0xAD, DESC))) fail(0xA5, r);
    step(0x03, 0);

    for (i = 0; i < 100000u && present(); i++) RES->lid_polls++;
    for (i = 0; i < 100000u && !present(); i++) RES->lid_polls++;
    if (!present()) fail(0xA6, (int32_t)RES->lid_polls);
#endif
    if ((r = cmd(0x9300, 0x0001, 0, 0, MPED))) fail(0xA7, r);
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
