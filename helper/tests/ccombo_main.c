/* ccombo_main.c - smpcpad.c on the host for test_combo, the SMPC registers an array (REG8), with sbc.c for PAD.
 * Lines on stdin:
 *   FRAME HELD               pad_combo(HELD, FRAME); prints FRAME when it fires
 *   r FRAME HELD FIELDS      a PAD body (next seq) to sbc_pad_in at FRAME, after a WELCOME with SB_CAP_DEBUG
 *   p FRAME HELD             port 1's pad answers HELD; prints "h FRAME <pad_collect()>", then FRAME if the combo fired */
#include <stdio.h>
#include <string.h>

#include "nlc.h"
#include "sbc.h"
#include "smpcpad.h"

volatile uint8_t host_smpc[0x80];
uint32_t g_frames, g_fps = 60;

void tick_quiet(void) {}
bool before(uint32_t deadline) { return (int32_t)(g_frames - deadline) < 0; }
void nlc_drain(void) {}
int saturn_io_read_raw(uint8_t* buf, int max) { return 0; }
int saturn_io_write_raw(const uint8_t* buf, int len) { return len; }
int saturn_io_modem_dcd(void) { return 1; }

static void port1(uint16_t held)
{
    memset((void*)host_smpc, 0, sizeof(host_smpc));
    host_smpc[0x21] = 0xF1;                     /* OREG0: connected, one peripheral */
    host_smpc[0x23] = 0x02;                     /* OREG1: a digital pad, 2 data bytes */
    host_smpc[0x25] = (uint8_t)~held;           /* active low */
    host_smpc[0x27] = (uint8_t)(~held >> 8);
    host_smpc[0x29] = 0xF0;                     /* port 2: nothing */
}

int main(void)
{
    char line[128];
    unsigned f, held, fields;
    uint8_t seq = 0;
    sbc_helper_caps = SB_CAP_DEBUG;
    while (fgets(line, sizeof(line), stdin)) {
        if (sscanf(line, "r %u %x %u", &f, &held, &fields) == 3) {
            uint8_t b[4] = { ++seq, (uint8_t)(held >> 8), (uint8_t)held, (uint8_t)fields };
            g_frames = f;
            sbc_pad_in(b, 4);
        } else if (sscanf(line, "p %u %x", &f, &held) == 2) {
            port1((uint16_t)held);
            g_frames = f;
            uint16_t now = pad_collect();
            printf("h %u %x\n", f, now);
            if (pad_combo(now, f)) printf("%u\n", f);
        } else if (sscanf(line, "%u %x", &f, &held) == 2) {
            if (pad_combo((uint16_t)held, f)) printf("%u\n", f);
        }
    }
    return 0;
}
