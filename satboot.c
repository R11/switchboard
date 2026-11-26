// SPDX-License-Identifier: MIT
/* satboot.c - the region-free BIOS boot of the disc in the drive, linked into .low (0x002F0000) and run from there:
 * the BIOS writes the target's IP over 0x06002000-0x06009FFF, where the switchboard runs. The CD block steps follow
 * the user's own ownhw/cdb.c (satiator-menu, MIT). Nothing here may call code outside .low. */
#include <stdint.h>
#include "satlaunch.h"

#define HIRQ    (*(volatile uint16_t *)0x25890008u)
#define CR(n)   (*(volatile uint16_t *)(0x25890018u + 4u * (n)))
#define DATA    (*(volatile uint32_t *)0x25818000u)
#define CMOK 0x0001
#define DRDY 0x0002
#define PEND 0x0010
#define DCHG 0x0020
#define ESEL 0x0040
#define EHST 0x0080
#define EFLS 0x0200
#define SPINS 0x00400000u
#define LONG  0x01000000u
#define IPBUF ((uint32_t *)0x002E0000u)
#define SMPC_SF   (*(volatile uint8_t *)0x20100063u)
#define SMPC_COM  (*(volatile uint8_t *)0x2010001Fu)
#define SMPC_IREG(n) (*(volatile uint8_t *)(0x20100001u + 2u * (n)))
#define SMPC_OREG(n) (*(volatile uint8_t *)(0x20100021u + 2u * (n)))

static int wait_bits(uint16_t bits, uint32_t spins)
{
    while (spins--)
        if (HIRQ & bits) return 0;
    return -1;
}

static int cmd(uint16_t a, uint16_t b, uint16_t c, uint16_t d, uint16_t clear)
{
    if (wait_bits(CMOK, SPINS)) return -1;
    HIRQ = (uint16_t)~(CMOK | clear);
    CR(0) = a; CR(1) = b; CR(2) = c; CR(3) = d;
    if (wait_bits(CMOK, SPINS)) return -1;
    return (CR(0) >> 8) == 0xFF ? -2 : 0;
}

static int cmd_wait(uint16_t a, uint16_t b, uint16_t c, uint16_t d, uint16_t done)
{
    return cmd(a, b, c, d, done) ? -1 : wait_bits(done, SPINS);
}

static int read_ip(void)
{
    uint32_t* p = IPBUF;
    if (cmd_wait(0x4800, 0, 0, 0, ESEL)) return -10;                     /* clear partition 0 */
    if (cmd_wait(0x3000, 0, 0, 0, ESEL)) return -11;                     /* CD device to filter 0 */
    if (cmd_wait(0x4601, 0, 0, 0, ESEL)) return -12;                     /* filter 0 to partition 0 */
    if (cmd(0x1080, 150, 0x0080, 16, PEND)) return -13;                  /* play FAD 150, 16 sectors */
    for (uint32_t t = 0;; t++) {
        if (t > 0x40000u) return -14;
        if (!cmd(0x5100, 0, 0, 0, 0) && CR(3) >= 16) break;
    }
    if (cmd(0x6300, 0, 0, 16, DRDY | EHST) || wait_bits(DRDY, SPINS)) return -15;
    for (uint32_t n = 16u * 512u; n; n--) *p++ = DATA;
    (void)cmd(0x0600, 0, 0, 0, 0);
    HIRQ = (uint16_t)~DRDY;
    return wait_bits(EHST, SPINS) ? -16 : 0;
}

static int put_ip(void)
{
    const uint32_t* p = IPBUF;
    if (cmd(0x6400, 0, 0, 16, DRDY | EHST) || wait_bits(DRDY, SPINS)) return -20;
    for (uint32_t n = 16u * 512u; n; n--) DATA = *p++;
    (void)cmd(0x0600, 0, 0, 0, 0);
    HIRQ = (uint16_t)~DRDY;
    return wait_bits(EHST, SPINS) ? -21 : 0;
}

static uint8_t area_code(void)
{
    uint32_t i;
    for (i = 0; i < SPINS && (SMPC_SF & 1); i++) {}
    SMPC_IREG(0) = 0x01; SMPC_IREG(1) = 0x00; SMPC_IREG(2) = 0xF0;
    SMPC_SF = 1;
    SMPC_COM = 0x10;                                                    /* INTBACK, status only */
    for (i = 0; i < SPINS && (SMPC_SF & 1); i++) {}
    return SMPC_OREG(9);
}

/* The IP's area letters and the area sector's text for this console's area, when the image lacks its letter. */
static void region(uint8_t* ip)
{
    static const char names[] = "JJAPAN\0TTAIWAN and PHILIPINES\0UUSA and CANADA\0BBRAZIL\0KKOREA\0AASIA PAL area\0"
                                "EEUROPE\0LLATIN AMERICA\0";
    static const uint8_t ids[] = { 1, 2, 4, 5, 6, 10, 12, 13 };
    uint8_t area = area_code();
    const char* n = names;
    int k = 0;
    while (k < 8 && ids[k] != area) {
        while (*n) n++;
        n++;
        k++;
    }
    if (k == 8) return;
    for (int i = 0; i < 16; i++) if (ip[0x40 + i] == (uint8_t)n[0]) return;
    for (int i = 0; i < 16; i++) ip[0x40 + i] = ' ';
    ip[0x40] = (uint8_t)n[0];
    uint8_t* f = ip + 0xE00;
    for (int i = 0; i < 0x20; i++) f[i] = ' ';
    f[0] = 0xA0; f[1] = 0x0E; f[2] = 0x00; f[3] = 0x09;
    f[4] = 'F'; f[5] = 'o'; f[6] = 'r'; f[7] = ' ';
    int j = 8;
    for (const char* c = n + 1; *c && j < 0x1F; c++) f[j++] = (uint8_t)*c;
    f[j] = '.';
}

int sat_boot(void)
{
    int r;
    *(volatile uint32_t *)0x06000278u = 0;
    *(volatile uint32_t *)0x0600027Cu = 0;
    (void)cmd(0x7500, 0, 0, 0, EFLS);                                   /* abort file */
    (void)cmd(0x0600, 0, 0, 0, 0);                                      /* end transfer */
    HIRQ = (uint16_t)~DRDY;
    (void)cmd_wait(0x48FC, 0, 0, 0, ESEL);                              /* reset every selector */
    (void)cmd_wait(0x6000, 0, 0, 0, ESEL);                              /* 2048-byte sectors both ways */
    HIRQ = (uint16_t)~(DCHG | EFLS);
    if (!cmd(0xE000, 0, 0, 0, EFLS) && !wait_bits(EFLS, LONG)) {        /* authenticate the disc, let it settle */
        for (uint32_t t = 0; t < 0x10000u; t++)
            if (!cmd(0x0000, 0, 0, 0, 0) && (CR(0) >> 8 & 0x0F) == 0x01) break;
    }
    if ((r = read_ip())) return r;
    region((uint8_t*)IPBUF);
    if ((r = put_ip())) return r;
    if (*(uint16_t**)0x2174u == (uint16_t*)0x06000380u) *(volatile uint16_t*)0x06000380u = 1;
    else if (*(uint16_t**)0x2A04u == (uint16_t*)0x060003A0u) *(volatile uint16_t*)0x060003A0u = 1;
    else return -30;                                                    /* a BIOS we do not know */
    do {
        r = (*(int (**)(void))0x06000288u)();
    } while (r == 1);
    return -40;
}
