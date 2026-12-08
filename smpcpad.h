/* smpcpad.h - the digital pads on either port through SMPC INTBACK, no SGL and no interrupts. */

#ifndef SMPCPAD_H
#define SMPCPAD_H

#include <stdbool.h>
#include <stdint.h>

#define SMPC_COMREG 0x2010001Fu
#define SMPC_SR     0x20100061u
#define SMPC_SF     0x20100063u
#define SMPC_IREG(n) (0x20100001u + 2u * (n))
#define SMPC_OREG(n) (0x20100021u + 2u * (n))

enum { PAD_B = 1, PAD_C = 2, PAD_A = 4, PAD_START = 8,
       PAD_UP = 16, PAD_DOWN = 32, PAD_LEFT = 64, PAD_RIGHT = 128,
       PAD_L = 0x800, PAD_Z = 0x1000, PAD_Y = 0x2000, PAD_X = 0x4000, PAD_R = 0x8000 };
#define PAD_ABCS (PAD_A | PAD_B | PAD_C | PAD_START)
#define PAD_COMBO_FRAMES 8u

extern bool g_pad_busy;          /* an INTBACK is in flight: pad_collect() owes its answer */

bool     smpc_idle(void);        /* waits a bounded time for the SMPC */
void     pad_begin(void);        /* starts an INTBACK */
uint16_t pad_collect(void);      /* held buttons, from either port's digital or 3D pad, and sbc_remote_pad's */
/* Feed every pad read: true once per hold, when A+B+C+Start stayed held across reads PAD_COMBO_FRAMES apart. */
bool     pad_combo(uint16_t held, uint32_t frame);

#endif
