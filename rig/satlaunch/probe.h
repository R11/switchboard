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
} probe_res_t;
#define RES ((volatile probe_res_t *)0x002EF000u)
#define RES_MAGIC 0x534C4E43u

/* The step as the whole screen's colour, for a real Saturn: VDP2 layers off, back screen one RGB555 colour. */
static inline void probe_colour(uint32_t step)
{
    uint16_t c = step >= 0xA0 ? 0x001F : step >= 0x20 ? 0x7FFF : step == 0x04 ? 0x03E0
               : step == 0x03 ? 0x03FF : step == 0x02 ? 0x7FE0 : 0x7C00;
    *(volatile uint16_t *)0x25E7FFFEu = c;
    *(volatile uint16_t *)0x25F800ACu = 0x0003;
    *(volatile uint16_t *)0x25F800AEu = 0xFFFF;
    *(volatile uint16_t *)0x25F80020u = 0;
    *(volatile uint16_t *)0x25F80000u |= 0x8000;
}

void probe_boot(void);
#endif
