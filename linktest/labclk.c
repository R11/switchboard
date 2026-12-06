/* labclk.c - see labclk.h. */

#include "labclk.h"

#ifndef LAB_IO                         /* helper/tests/clabclk_main.c builds this file on the host */
#define LAB_IO(a) (*(volatile uint8_t*)(a))
#endif
#define FRT_FRCH LAB_IO(0xFFFFFE12u)
#define FRT_FRCL LAB_IO(0xFFFFFE13u)
#define FRT_TCR  LAB_IO(0xFFFFFE16u)
#ifndef LAB_BIOS                       /* the host build (clabclk_main.c) brings its own SCU */
#define BIOS_SET_SCU_INT  (*(void (**)(uint32_t, void (*)(void)))0x06000300u)
#define BIOS_GET_SCU_INT  (*(void* (**)(uint32_t))0x06000304u)
#define BIOS_CHG_SCU_MASK (*(void (**)(uint32_t, uint32_t))0x06000344u)
#define SCU_IST_KEEP(m)   (*(volatile uint32_t*)0x25FE00A4u = (m))      /* IST: a 0 written clears, a 1 keeps */
#endif
#define VBLANK_IN 0x40
#define LABCLK_EDGE_WAIT 900u           /* FRT ticks (phi/128): a quarter field, past VBlank's ~550 */

volatile uint32_t lab_fields;
volatile uint8_t lab_clk_on;
static volatile uint16_t s_latch;
static volatile uint32_t s_sum, s_n;
static volatile uint16_t s_fast_extra;  /* ticks the timed phi/8 spans added to this field past its phi/128 ones */
static volatile uint8_t s_skip = 2;
static uint32_t s_polls;                /* polled field edges seen (labclk_polled), the interrupt on or off */
static uint16_t s_fast_at;
static void* s_old;

static uint16_t frt_raw(void) { uint8_t h = FRT_FRCH; return (uint16_t)(h << 8 | FRT_FRCL); }

static void vblank_in(void)
{
    uint16_t t = frt_raw(), d = (uint16_t)(t - s_latch - s_fast_extra);
    s_latch = t;
    s_fast_extra = 0;
    lab_fields++;
    if (s_skip) s_skip--;
    else { s_sum += d; s_n++; }
}

/* The polled field edge: while the interrupt is off (a step's irq 0) it counts the field in the interrupt's place. */
void labclk_polled(uint16_t t)
{
    s_polls++;
    if (!lab_clk_on) { s_latch = t; lab_fields++; }
}

#ifdef __sh__
static uint32_t sr_get(void) { uint32_t sr; __asm__ volatile("stc sr,%0" : "=r"(sr)); return sr; }
static void sr_set(uint32_t sr) { __asm__ volatile("ldc %0,sr" : : "r"(sr) : "memory"); }
#else
static uint32_t s_sr;
static uint32_t sr_get(void) { return s_sr; }
static void sr_set(uint32_t sr) { s_sr = sr; }
#endif

void tick_quiet(void);

void labclk_on(void)
{
    if (lab_clk_on) return;
    sr_set(sr_get() | 0xF0);
    s_old = BIOS_GET_SCU_INT(VBLANK_IN);
    s_skip = 2;
    BIOS_SET_SCU_INT(VBLANK_IN, vblank_in);
    /* A VBlank-IN latched while it was masked (a step's irq 0) would be taken at once on unmask, a field the polled
     * edge already counted (rehearsal 1, N3: every irq 0 step "missed" 1): poll the edge once more, then clear it. */
    tick_quiet();
    SCU_IST_KEEP(~1u);
    BIOS_CHG_SCU_MASK(~1u, 0);
    lab_clk_on = 1;
    sr_set((sr_get() & ~0xF0u) | 0xE0);
}

void labclk_off(void)
{
    if (!lab_clk_on) return;
    sr_set(sr_get() | 0xF0);
    BIOS_CHG_SCU_MASK(~0u, 1);
    BIOS_SET_SCU_INT(VBLANK_IN, (void (*)(void))s_old);
    lab_clk_on = 0;
}

uint16_t labclk_frt(void)
{
    if (!lab_clk_on) return frt_raw();
    uint32_t sr = sr_get();
    sr_set(sr | 0xF0);
    uint16_t t = frt_raw();
    sr_set(sr);
    return t;
}

void labclk_now(uint32_t* field, uint16_t* frt)
{
    uint32_t sr = sr_get();
    sr_set(sr | 0xF0);
    uint16_t t = frt_raw();
    *field = lab_fields;
    *frt = (uint16_t)(t - s_latch);
    sr_set(sr);
}

void labclk_put(uint8_t* b, int* o)
{
    uint32_t f;
    uint16_t t;
    labclk_now(&f, &t);
    for (int s = 24; s >= 0; s -= 8) b[(*o)++] = (uint8_t)(f >> s);
    b[(*o)++] = (uint8_t)(t >> 8);
    b[(*o)++] = (uint8_t)t;
}

uint32_t labclk_tpf16(int restart)
{
    uint32_t sr = sr_get();
    sr_set(sr | 0xF0);
    uint32_t sum = s_sum, n = s_n;
    if (restart) s_sum = s_n = 0;
    sr_set(sr);
    return n ? sum * 16u / n : 0;
}

void labclk_fast(int on)
{
    uint32_t sr = sr_get();
    sr_set(sr | 0xF0);
    /* the span's ticks counted 16 a phi/128 tick: 15 of each 16 come off the field's, which stays a sample (a timed
     * group every few microseconds left none: rehearsal 1, N2). A span is microseconds to milliseconds; one near a
     * whole field would wrap the u16 field ticks. */
    if (on) s_fast_at = frt_raw();
    FRT_TCR = on ? 0x00 : 0x02;
    if (!on) {
        uint16_t n = (uint16_t)(frt_raw() - s_fast_at);
        s_fast_extra = (uint16_t)(s_fast_extra + n - n / 16u);
    }
    sr_set(sr);
}

#ifdef LAB_HOST_TEST
void labclk_test_vblank(void) { vblank_in(); }
#endif

void labclk_next_field(void)
{
    uint32_t f = lab_fields, p = s_polls, i = 0;
    /* The polled edge too: with the interrupt off (a step's irq 0) only it counts a field, and without it the wait
     * would run its whole bound (about 1 s) blind while the line fills the FIFO. */
    for (; i < 4000000u && lab_fields == f; i++)
        tick_quiet();
    /* With it on, the interrupt can count the field just after a tick_quiet read TVSTAT, and DECODE and XOR then sort
     * their samples for longer than VBlank lasts: the polled count never saw that edge, "1 field missed" (rehearsal
     * 2, N3). Poll on until it has, within a quarter field (VBlank is ~2.5 ms of it). */
    uint16_t t0 = labclk_frt();
    for (; i < 4000000u && s_polls == p && (uint16_t)(labclk_frt() - t0) < LABCLK_EDGE_WAIT; i++)
        tick_quiet();
}
