/* satret.c - back to the Satiator's own menu: through Aether's in-game-reset guard when it is installed, else the steps
 * of Aether's in-game reset (menu/launcher/igrstub.c, Copyright (c) 2026 Farkus, BSD-3-Clause, docs/licences.md) on
 * satcmd.c's bounded commands. */
#include <stdint.h>
#include "satcmd.h"
#include "satret.h"

#ifdef SATRET_HOST
#include "satret_host.h"
#else
#define REG8(a)  (*(volatile uint8_t *)(a))
#define REG16(a) (*(volatile uint16_t *)(a))
#define REG32(a) (*(volatile uint32_t *)(a))
#define SR_GET(sr) __asm__ volatile("stc sr,%0" : "=r"(sr))
#define SR_SET(sr) __asm__ volatile("ldc %0,sr" : : "r"(sr) : "memory")
#define JUMP(a)  ((void (*)(void))(a))()
#endif
#define SMPC_SR    REG8(0x20100061u)
#define SMPC_SF    REG8(0x20100063u)
#define SMPC_COM   REG8(0x2010001Fu)
#define SMPC_IREG0 REG8(0x20100001u)
#define SCSP_MVOL  REG16(0x25B00400u)
#define TVSTAT     REG16(0x25F80004u)
#define IGR_EXECDMP REG32(0x0600026Cu)   /* SYS_EXECDMP: Aether points it at its guard */
#define IGR_GUARD   0x060003C0u
#define HIRQ_DCHG   0x0020u
#define QUIET_SPINS 200000u
#define GONE_FRAMES 300u
#define SYSRES_TRIES 5u

static void smpc_idle(void)
{
    for (uint32_t i = 0; i < SATC_SPINS && (SMPC_SF & 1); i++) {}
}

/* The disc the Satiator presented has gone: the CD block's periodic report (no command pending) says OPEN or NODISC. */
static int disc_gone(void)
{
    if (!(SATC_HIRQ & SATC_CMOK)) return 0;
    uint8_t s = (uint8_t)(SATC_CR(0) >> 8);
    (void)SATC_CR(1); (void)SATC_CR(2); (void)SATC_CR(3);
    return s != 0xFF && (s & 0x2E) == 0x26;
}

/* SYSRES after V-blank-in and six lines (the SMPC manual's 300 us), a pending INTBACK broken first; retried. */
static void sysres(void)
{
    for (uint32_t t = 0; t < SYSRES_TRIES; t++) {
        smpc_idle();
        if (SMPC_SR & 0x20) { SMPC_IREG0 = 0x40; smpc_idle(); }
        satc_vblank();
        for (uint32_t n = 0, k = 0, last = 0, v; n < 0x100000u && k < 6; n++) {
            v = TVSTAT & 4u;
            k += v && !last;
            last = v;
        }
        SMPC_SF = 1;
        SMPC_COM = 0x0D;
        for (uint32_t f = 0; f < 60u; f++) satc_vblank();
    }
}

int satiator_return(void)
{
    uint32_t sr, f;
    SR_GET(sr);
    SR_SET(sr | 0xF0u);
    /* Aether's guard returns without SYSRES, so the call survives; its stub reads a set DCHG as a lid exit. */
    if (IGR_EXECDMP == IGR_GUARD) {
        SATC_HIRQ = (uint16_t)~HIRQ_DCHG;
        JUMP(IGR_GUARD);
    }
    SCSP_MVOL = (uint16_t)(SCSP_MVOL & ~0x000Fu);
    for (f = 0; f < 10u && !(SATC_HIRQ & SATC_CMOK); f++) satc_vblank();      /* a command left pending */
    (void)satc_cmd(0x7500, 0, 0, 0, SATC_EFLS, QUIET_SPINS);                  /* abort file */
    (void)satc_cmd(0x0600, 0, 0, 0, 0, QUIET_SPINS);                          /* end data transfer */
    (void)satc_cmd(0x11FF, 0xFFFF, 0x00FF, 0xFFFF, 0, QUIET_SPINS);           /* pause */
    (void)satc_cmd(0x48FC, 0, 0, 0, SATC_ESEL, QUIET_SPINS);                  /* reset selectors */
    if (!satc_api()) {
        SR_SET(sr);
        return -1;
    }
    (void)satc_cmd(0x0400, 0x0001, 0x0000, 0x040F, 0, SATC_SPINS);           /* stop the emulated drive */
    (void)satc_str_call(0xAD, "", 0, 0);                                      /* s_emulate(""): no image */
    for (f = 0; f < GONE_FRAMES && !disc_gone(); f++) satc_vblank();
    (void)satc_str_call(0xAC, "/", 0, 0);
    satc_cd_mode();
    sysres();                                                                 /* the Satiator then boots its menu */
    SR_SET(sr);
    return -5;
}
