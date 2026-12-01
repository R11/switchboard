/* boot.c - the Satiator menu's region-free disc boot (jhloader.c), run from low work RAM:
 * the BIOS writes the target's IP over 0x06002000-0x06009FFF and its 1st read wherever the IP says. */
#include <stdint.h>
#include <ownhw/cdb.h>
#include <ownhw/bios.h>
#include "probe.h"

#ifndef IPBUF_ADDR
#define IPBUF_ADDR 0x002E0000u
#endif
#define IPBUF ((uint8_t *)IPBUF_ADDR)

static void step(uint32_t s, int32_t v) { RES->step = s; RES->val = v; probe_colour(s, v); }

void probe_boot(void)
{
    int r, i;
    *(volatile uint32_t *)0x06000278u = 0;
    *(volatile uint32_t *)0x0600027Cu = 0;
    cdb_abort_file();
    cdb_end_transfer();
    cdb_reset_selectors();
    cdb_set_sector_length(CDB_SLEN_2048, CDB_SLEN_2048);
    r = cdb_auth_disc();
    step(0x20, r);
    if ((r = cdb_read_sectors(IPBUF, 150, 16)) < 0) { step(0xE1, r); for (;;) {} }
    for (i = 0; i < 16; i++) RES->ip[i] = IPBUF[i];
    if ((r = cdb_put_sectors(0, IPBUF, 16)) < 0) { step(0xE2, r); for (;;) {} }
    if (*(uint16_t **)0x2174u == (uint16_t *)0x06000380u) *(volatile uint16_t *)0x06000380u = 1;
    else if (*(uint16_t **)0x2A04u == (uint16_t *)0x060003A0u) *(volatile uint16_t *)0x060003A0u = 1;
    else { step(0xE3, 0); for (;;) {} }
#ifdef CANARY
    for (i = 0x4000; i < 0x10000; i += 4) *(volatile uint32_t *)(0x06000000u + i) = 0xC0DE0000u | (uint32_t)i;
    RES->dmg_lo = RES->dmg_hi = 0;
#endif
    step(0x21, 0);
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
    step(0xE4, r);
    for (;;) {}
}
