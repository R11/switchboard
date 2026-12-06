/* labclk.h - lab mode's field clock: a VBlank-IN interrupt counts fields and latches the FRT (phi/128), so a blocking
 * SD command loses no field. Only while lab mode runs; SR is then at level 14. */

#ifndef LABCLK_H
#define LABCLK_H

#include <stdint.h>

extern volatile uint32_t lab_fields;
extern volatile uint8_t lab_clk_on;

void labclk_on(void);
void labclk_off(void);
/* FRT now; masks the interrupt around the two byte reads while the clock is on (the IRQ reads the FRT too). */
uint16_t labclk_frt(void);
/* The S-stamp now: the interrupt-counted field and FRT ticks since its VBlank-IN. */
void labclk_now(uint32_t* field, uint16_t* frt);
void labclk_put(uint8_t* b, int* o);
/* FRT ticks per field x16 over the clean fields since the last restart (0: none yet). */
uint32_t labclk_tpf16(int restart);
/* phi/8 (on) or back to phi/128 for a timed span: the span's extra ticks are taken off its field's. */
void labclk_fast(int on);
/* Waits for the next field: the interrupt's, or with it off the polled edge's (tick_quiet), bounded. */
void labclk_next_field(void);
/* The polled field edge (tick_quiet), with the FRT there: while the interrupt is off (a step's irq 0) it counts the
 * field in the interrupt's place, so lab_fields and the stamps go on. */
void labclk_polled(uint16_t t);

#endif
