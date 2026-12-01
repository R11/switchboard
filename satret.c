/* satret.c - libsatiator's s_reset_to_satiator (public domain, James Laird-Wah) with every CD block wait bounded:
 * without a Satiator its unbounded waits spin forever with interrupts masked. */
#include <stdint.h>
#include "satret.h"

#define HIRQ    (*(volatile uint16_t*)0x25890008u)
#define CR(n)   (*(volatile uint16_t*)(0x25890018u + 4u * (n)))
#define CMOK    0x0001
#define EFLS    0x0200
#define MPED    0x0800
#define S_BOOT_NO_AUTOLOAD 0x2f9862acu

static int cmd(uint16_t a, uint16_t b, uint16_t c, uint16_t d, uint16_t wait)
{
    uint32_t i;
    HIRQ = (uint16_t)~(CMOK | wait);
    CR(0) = a; CR(1) = b; CR(2) = c; CR(3) = d;
    for (i = 0; i < 3000000u && !(HIRQ & CMOK); i++) {}
    if (!(HIRQ & CMOK)) return -1;
    for (i = 0; wait && i < 3000000u && !(HIRQ & wait); i++) {}
    return wait && !(HIRQ & wait) ? -1 : 0;
}

static void cd_mode(void) { (void)cmd(0x9300, 0x0001, 0, 0, MPED); }

int satiator_return(void)
{
    typedef int (*mpeg_rom_fn)(uint32_t index, uint32_t size, uint32_t addr);
    /* No 9300 first: from a running disc it gets no MPED on real hardware (CD-ROM mode); it only leaves API mode. */
    if (cmd(0xE000, 0x0000, 0x00C1, 0x05E7, EFLS)) { cd_mode(); return -1; }   /* API mode */
    if (cmd(0x0100, 0, 0, 0, 0) || (CR(2) & 0xFF) != 2) { cd_mode(); return -3; }   /* MPEG version 2: a Satiator */
    (void)cmd(0x0400, 0x0001, 0x0000, 0x040F, 0);                   /* stop the emulated drive */
    int r = (*(mpeg_rom_fn*)0x06000298u)(2, 2, 0x200000u);         /* BIOS: its menu into low work RAM */
    if (r < 0) { cd_mode(); return -4; }
    ((void (*)(uint32_t))0x200000u)(S_BOOT_NO_AUTOLOAD);
    return -5;
}
