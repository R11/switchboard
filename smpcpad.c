/* smpcpad.c - see smpcpad.h. */

#include "nlc.h"
#include "sbc.h"
#include "smpcpad.h"

#ifndef REG8                     /* host tests map the SMPC registers onto an array */
#define REG8(a) (*(volatile uint8_t*)(a))
#endif

bool g_pad_busy;

bool smpc_idle(void)
{
    for (uint32_t i = 0; i < 200000u; i++)
        if (!(REG8(SMPC_SF) & 1)) return true;
    return false;
}

void pad_begin(void)
{
    REG8(SMPC_SF) = 1;
    REG8(SMPC_IREG(0)) = 0x00;   /* no SMPC status */
    REG8(SMPC_IREG(1)) = 0x08;   /* peripheral data, 15-byte mode */
    REG8(SMPC_IREG(2)) = 0xF0;
    REG8(SMPC_COMREG) = 0x10;    /* INTBACK */
    g_pad_busy = true;
}

/* The bench's virtual pad may sit on port 2. */
uint16_t pad_collect(void)
{
    uint16_t held = 0;
    g_pad_busy = false;
    int o = 0;
    for (int port = 0; port < 2 && o < 30; port++) {
        uint8_t st = REG8(SMPC_OREG(o++));
        if ((st & 0xF0) != 0xF0 || (st & 0x0F) == 0) continue;
        uint8_t id = REG8(SMPC_OREG(o));
        uint16_t raw = (uint16_t)((REG8(SMPC_OREG(o + 2)) << 8) | REG8(SMPC_OREG(o + 1)));
        if ((st & 0x0F) == 1 && (id == 0x02 || id == 0x16)) held |= (uint16_t)~raw;
        o += 1 + (id & 0x0F);
    }
    if (REG8(SMPC_SR) & 0x20) REG8(SMPC_IREG(0)) = 0x40;   /* break the rest */
    return held | sbc_remote_pad(g_frames);
}

bool pad_combo(uint16_t held, uint32_t frame)
{
    static bool on, fired;
    static uint32_t since;
    if ((held & PAD_ABCS) != PAD_ABCS) { on = fired = false; return false; }
    if (!on) { on = true; since = frame; return false; }
    if (fired || frame - since < PAD_COMBO_FRAMES) return false;
    fired = true;
    return true;
}
