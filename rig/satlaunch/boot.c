/* boot.c - a region-free disc boot after jhloader.c, run from low work RAM: the BIOS writes the target's IP over
 * 0x06002000-0x06009FFF and its 1st read wherever the IP says. Variant E uses the BIOS's own loadcd calls; F follows
 * iapetus's read (the shipping menu's library); G is ownhw's sequence, patient; H is adapted from Aether's cdblk.c
 * (Copyright (c) 2026 Farkus, BSD-3-Clause, docs/licences.md); the rest call ownhw/cdb.c.
 * Clear ESEL before a selector command and wait for it: a stale ESEL let the BIOS boot hang (Beetle). */
#include <stdint.h>
#include <ownhw/cdb.h>
#include <ownhw/bios.h>
#include "probe.h"

#ifndef IPBUF_ADDR
#define IPBUF_ADDR 0x002E0000u
#endif
#define IPBUF ((uint8_t *)IPBUF_ADDR)

static void show(uint32_t s, int32_t v, uint32_t sub)
{
    RES->step = s; RES->val = v; RES->sub = sub; probe_colour(s, v, sub);
}
static void stop(uint32_t s, int32_t v, uint32_t sub) { show(s, v, sub); for (;;) {} }
static void pause(uint32_t n) { volatile uint32_t i; for (i = 0; i < n; i++) {} }

#if defined(VARIANT_F) || defined(VARIANT_G) || defined(VARIANT_H)
#define HIRQ    (*(volatile uint16_t *)0x25890008u)
#define CR(n)   (*(volatile uint16_t *)(0x25890018u + 4u * (n)))
#define DATA    (*(volatile uint32_t *)0x25818000u)
#define CMOK 0x0001
#define DRDY 0x0002
#define CSCT 0x0004
#define PEND 0x0010
#define DCHG 0x0020
#define ESEL 0x0040
#define EHST 0x0080
#define EFLS 0x0200
#define TVSTAT  (*(volatile uint16_t *)0x25F80004u)
#define BOUND 0x01000000u
#define E_TIME 1    /* the failure kinds, shown as yellow stripes */
#define E_REJECT 2
#define E_WAIT 3
#define E_FATAL 4
#define E_SHORT 5
#ifdef VARIANT_G
#define RETRIES 2000u
#else
#define RETRIES 0u
#endif

static int bit(uint16_t b) { uint32_t n = BOUND; while (n--) if (HIRQ & b) return 0; return E_TIME; }

#ifdef VARIANT_H
#define FRAMES 600u

static void vblank(void)
{
    uint32_t i;
    for (i = 0; i < 1000000u && (TVSTAT & 8); i++) {}
    for (i = 0; i < 1000000u && !(TVSTAT & 8); i++) {}
}

/* LIBCD's command: CMOK first, `mask` cleared with CMOK on issue, then its answer. 0 or a failure kind. */
static int lcd(uint16_t a, uint16_t b, uint16_t c, uint16_t d, uint16_t mask)
{
    if (bit(CMOK)) return E_TIME;
    HIRQ = (uint16_t)~(CMOK | mask);
    CR(0) = a; CR(1) = b; CR(2) = c; CR(3) = d;
    if (bit(CMOK)) return E_TIME;
    if ((CR(0) >> 8) == 0xFF) return E_REJECT;
    return CR(0) & 0x8000 ? E_WAIT : 0;
}

/* E000 waits for EFLS; then the result (CR2) once a frame until it is not 0. Negative: a failure kind. */
static int32_t aether_auth(void)
{
    uint32_t f;
    int r;
    HIRQ = (uint16_t)~(DCHG | EFLS);
    if ((r = lcd(0xE000, 0, 0, 0, EFLS)) || (r = bit(EFLS))) return -r;
    for (f = 0; f < FRAMES; f++) {
        if ((r = lcd(0xE100, 0, 0, 0, 0))) return -r;
        if (CR(1)) return CR(1);
        vblank();
    }
    return 0;
}

/* 16 sectors from FAD 150 into IPBUF: 0, or sub * 16 + kind. No settle: the count is polled once a frame for 10 s. */
static int aether_read(void)
{
    uint32_t *p = (uint32_t *)IPBUF, w, f;
    int r;
    (void)bit(ESEL);
    if ((r = lcd(0x3000, 0, 0, 0, ESEL))) return 0x40 + r;
    if ((r = lcd(0x1080, 150, 0x0080, 16, 0))) return 0x50 + r;
    for (f = 0;; f++) {
        if ((r = lcd(0x5100, 0, 0, 0, 0))) return 0x60 + r;
        if (CR(3) >= 16) break;
        if (f > FRAMES) return 0x60 + E_SHORT;
        vblank();
    }
    if ((r = lcd(0x6300, 0, 0, 16, EHST | DRDY)) || (r = bit(DRDY))) return 0x70 + r;
    for (w = 16u * 512u; w; w--) *p++ = DATA;
    (void)lcd(0x0600, 0, 0, 0, 0);
    HIRQ = (uint16_t)~DRDY | CMOK;
    (void)bit(EHST);
    return 0;
}

static int aether_put(void)
{
    const uint32_t *p = (const uint32_t *)IPBUF;
    uint32_t w;
    int r;
    if ((r = lcd(0x6400, 0, 0, 16, EHST | DRDY))) return 0x10 + r;
    if ((r = bit(DRDY))) return 0x20 + r;
    for (w = 16u * 512u; w; w--) DATA = *p++;
    (void)lcd(0x0600, 0, 0, 0, 0);
    HIRQ = (uint16_t)~DRDY | CMOK;
    return (r = bit(EHST)) ? 0x30 + r : 0;
}
#else

/* One command: 0 or a failure kind. G retries a command the CD block answers WAIT. */
static int cdc(uint16_t a, uint16_t b, uint16_t c, uint16_t d, uint16_t clear)
{
    uint32_t t;
    for (t = 0;; t++) {
        if (bit(CMOK)) return E_TIME;
        HIRQ = (uint16_t)~(CMOK | clear);
        CR(0) = a; CR(1) = b; CR(2) = c; CR(3) = d;
        if (bit(CMOK)) return E_TIME;
        if ((CR(0) >> 8) == 0xFF) return E_REJECT;
        if (!(CR(0) & 0x8000)) return 0;
        if (t >= RETRIES) return E_WAIT;
        pause(20000);
    }
}

static int drive_status(void) { return cdc(0x0000, 0, 0, 0, 0) ? -1 : (CR(0) >> 8) & 0x0F; }

/* The drive settles in PAUSE after a seek; both libraries poll for it with a pause between polls. */
static int settle(void)
{
    uint32_t t;
    int st;
    for (t = 0; t < 4000u; t++) {
        pause(100000);
        if ((st = drive_status()) == 0x01) return 0;
        if (st == 0x0A) return E_FATAL;
    }
    return E_TIME;
}

static int setup(void)
{
    int r;
    (void)cdc(0x7500, 0, 0, 0, EFLS);
    (void)cdc(0x0600, 0, 0, 0, 0);
    HIRQ = (uint16_t)~DRDY;
    if ((r = cdc(0x48FC, 0, 0, 0, ESEL)) || (r = bit(ESEL))) return r;
    if ((r = cdc(0x6000, 0, 0, 0, ESEL)) || (r = bit(ESEL))) return r;
    return 0;
}

static int32_t auth(void)
{
    int r;
    HIRQ = (uint16_t)~(DCHG | EFLS);
    if ((r = cdc(0xE000, 0, 0, 0, EFLS)) || (r = bit(EFLS))) return -r;
    if ((r = settle())) return -r;
    if ((r = cdc(0xE100, 0, 0, 0, 0))) return -r;
    return CR(1);
}

/* Fills IPBUF with 16 sectors from FAD 150: 0, or sub * 16 + kind. */
static int read_ip(void)
{
    uint32_t *p = (uint32_t *)IPBUF, got = 0, n, w, t;
    int r;
#ifdef VARIANT_F
    if ((r = cdc(0x6000, 0, 0, 0, ESEL)) || (r = bit(ESEL))) return 0x10 + r;
    if ((r = cdc(0x4800, 0, 0, 0, ESEL)) || (r = bit(ESEL))) return 0x20 + r;
    if ((r = cdc(0x3000, 0, 0, 0, ESEL))) return 0x20 + r;
#else
    if ((r = settle())) return 0x10 + r;
    if ((r = cdc(0x4800, 0, 0, 0, ESEL)) || (r = bit(ESEL))) return 0x20 + r;
    if ((r = cdc(0x3000, 0, 0, 0, ESEL)) || (r = bit(ESEL))) return 0x20 + r;
    if ((r = cdc(0x4601, 0, 0, 0, ESEL)) || (r = bit(ESEL))) return 0x20 + r;
#endif
    HIRQ = (uint16_t)~(PEND | CSCT) | CMOK;
    if ((r = cdc(0x1080, 150, 0x0080, 16, 0))) return 0x30 + r;
    while (got < 16) {
        for (t = 0;; t++) {
            if (t > 400000u) return 0x40 + E_SHORT;
            if (cdc(0x5100, 0, 0, 0, 0)) continue;
            n = CR(3);
#ifdef VARIANT_F
            if (n) break;
#else
            if (n >= 16 - got) break;
#endif
        }
        if (n > 16 - got) n = 16 - got;
#ifdef VARIANT_F
        if ((r = cdc(0x6300, 0, 0, (uint16_t)n, EHST)) || (r = bit(DRDY | EHST))) return 0x50 + r;
#else
        if ((r = cdc(0x6300, 0, 0, (uint16_t)n, EHST | DRDY)) || (r = bit(DRDY))) return 0x50 + r;
#endif
        for (w = n * 512u; w; w--) *p++ = DATA;
        (void)cdc(0x0600, 0, 0, 0, 0);
        HIRQ = (uint16_t)~DRDY | CMOK;
#ifndef VARIANT_F
        if ((r = bit(EHST))) return 0x60 + r;
#endif
        got += n;
    }
    return 0;
}

static int put_ip(void)
{
    const uint32_t *p = (const uint32_t *)IPBUF;
    uint32_t w;
    int r;
    if ((r = cdc(0x6400, 0, 0, 16, EHST))) return 0x10 + r;
    if ((r = bit(DRDY))) return 0x20 + r;
    for (w = 16u * 512u; w; w--) DATA = *p++;
    (void)cdc(0x0600, 0, 0, 0, 0);
    HIRQ = (uint16_t)~DRDY | CMOK;
    return (r = bit(EHST)) ? 0x30 + r : 0;
}
#endif
#endif

void probe_boot(void)
{
    int r, i;
    *(volatile uint32_t *)0x06000278u = 0;
    *(volatile uint32_t *)0x0600027Cu = 0;
#if defined(VARIANT_H)
    (void)lcd(0x7500, 0, 0, 0, 0);
    (void)bit(EFLS);
    (void)lcd(0x0600, 0, 0, 0, 0);
    (void)lcd(0x48FC, 0, 0, 0, 0);
    (void)bit(ESEL);
    (void)lcd(0x6000, 0, 0, 0, 0);
    r = aether_auth();
    RES->auth = r;
    show(0x20, r, 0);
    pause(1500000);
    if ((r = aether_read())) stop(0xE1, r & 0xF, (uint32_t)r >> 4);
    for (i = 0; i < 16; i++) RES->ip[i] = IPBUF[i];
    if ((r = aether_put())) stop(0xE2, r & 0xF, (uint32_t)r >> 4);
    if (*(uint16_t **)0x2174u == (uint16_t *)0x06000380u) *(volatile uint16_t *)0x06000380u = 1;
    else if (*(uint16_t **)0x2A04u == (uint16_t *)0x060003A0u) *(volatile uint16_t *)0x060003A0u = 1;
    else stop(0xE3, 0, 0);
    show(0x21, 0, 0);
    {
        uint32_t sr, f = 0;
        __asm__ volatile("stc sr, %0" : "=r"(sr));
        __asm__ volatile("ldc %0, sr" : : "r"((sr & ~0xF0u) | 0x70u));   /* the BIOS boot's level: I = 7 */
        do {
            r = bios_boot_cd();
            RES->boot_calls++;
            vblank();
        } while (r == 1 && ++f < 1800u);
        stop(0xE4, r, r == 1);
    }
#elif defined(VARIANT_E)
    /* The BIOS reads the IP itself into 0x06002000; no region patch (rig images and console are both US). */
    r = (*(int (**)(void))0x0600029Cu)();
    RES->auth = r;
    show(0x20, r, 0);
    pause(1500000);
    if (r < 0) stop(0xE1, r, 1);
    r = (*(int (**)(void))0x060002CCu)();
    if (r < 0) stop(0xE1, r, 2);
    (void)i;
#else
#if defined(VARIANT_F) || defined(VARIANT_G)
    if ((r = setup())) stop(0xE1, r, 7);
    r = auth();
#else
    cdb_abort_file();
    cdb_end_transfer();
    cdb_reset_selectors();
    cdb_set_sector_length(CDB_SLEN_2048, CDB_SLEN_2048);
    r = cdb_auth_disc();
#endif
    RES->auth = r;
    show(0x20, r, 0);
    pause(1500000);
#if defined(VARIANT_F) || defined(VARIANT_G)
    if ((r = read_ip())) stop(0xE1, r & 0xF, (uint32_t)r >> 4);
    for (i = 0; i < 16; i++) RES->ip[i] = IPBUF[i];
    if ((r = put_ip())) stop(0xE2, r & 0xF, (uint32_t)r >> 4);
#else
    if ((r = cdb_read_sectors(IPBUF, 150, 16)) < 0) stop(0xE1, r, 0);
    for (i = 0; i < 16; i++) RES->ip[i] = IPBUF[i];
    if ((r = cdb_put_sectors(0, IPBUF, 16)) < 0) stop(0xE2, r, 0);
#endif
    if (*(uint16_t **)0x2174u == (uint16_t *)0x06000380u) *(volatile uint16_t *)0x06000380u = 1;
    else if (*(uint16_t **)0x2A04u == (uint16_t *)0x060003A0u) *(volatile uint16_t *)0x060003A0u = 1;
    else stop(0xE3, 0, 0);
#endif
#ifdef CANARY
    for (i = 0x4000; i < 0x10000; i += 4) *(volatile uint32_t *)(0x06000000u + i) = 0xC0DE0000u | (uint32_t)i;
    RES->dmg_lo = RES->dmg_hi = 0;
#endif
    show(0x21, 0, 0);
    do {
        r = bios_boot_cd();
        RES->boot_calls++;
#ifdef CANARY
        for (i = 0x4000; i < 0x10000; i += 4)
            if (*(volatile uint32_t *)(0x06000000u + i) != (0xC0DE0000u | (uint32_t)i)) {
                if (!RES->dmg_lo) RES->dmg_lo = 0x06000000u + i;
                RES->dmg_hi = 0x06000000u + i;
            }
#endif
    } while (r == 1);
    stop(0xE4, r, 0);
}
