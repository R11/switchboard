/* csatret_main.c - satret.c on the host for test_satret (stub/satret_host.h). argv: the word at 0x0600026C (hex) and
 * whether a Satiator answers (0/1). Prints, in order: "sr V" per SR write, "r32 A" per SYS_EXECDMP read, "jump A
 * HIRQ" (HIRQ as it is at the jump; the jump ends the run), "cmd OP" per CD block command and "call OP" per Satiator
 * call, then "ret R com C" (the SMPC command register) if satiator_return returns. */
#include <setjmp.h>
#include <stdio.h>
#include <stdlib.h>

#include "satcmd.h"
#include "satret.h"

static volatile uint8_t smpc[0x80];
static volatile uint16_t cdb[0x10], other;
static uint32_t execdmp;
static int api;
static jmp_buf done;

volatile uint8_t* host_ref8(uint32_t a)
{
    return a - 0x20100000u < sizeof smpc ? &smpc[a - 0x20100000u] : (volatile uint8_t*)&other;
}

volatile uint16_t* host_ref16(uint32_t a)
{
    return a - 0x25890000u < 0x40u ? &cdb[(a - 0x25890000u) / 4] : &other;
}

uint32_t host_r32(uint32_t a)
{
    printf("r32 %08x\n", (unsigned)a);
    return a == 0x0600026Cu ? execdmp : 0;
}

void host_sr(uint32_t v)
{
    printf("sr %02x\n", (unsigned)v);
}

void host_jump(uint32_t a)
{
    printf("jump %08x %04x\n", (unsigned)a, (unsigned)*host_ref16(0x25890008u));
    longjmp(done, 1);
}

int satc_cmd(uint16_t a, uint16_t b, uint16_t c, uint16_t d, uint16_t wait, uint32_t spins)
{
    (void)b; (void)c; (void)d; (void)wait; (void)spins;
    printf("cmd %04x\n", a);
    return 0;
}

int satc_api(void)
{
    printf("api %d\n", api);
    return api;
}

void satc_cd_mode(void)
{
    printf("cd_mode\n");
}

int satc_str_call(uint8_t op, const char* s, uint16_t flags, uint32_t* out)
{
    (void)s; (void)flags; (void)out;
    printf("call %02x\n", op);
    return 0;
}

void satc_vblank(void) {}

int main(int argc, char** argv)
{
    execdmp = argc > 1 ? (uint32_t)strtoul(argv[1], NULL, 16) : 0;
    api = argc > 2 ? atoi(argv[2]) : 1;
    *host_ref16(0x25890008u) = 0x0FE1;              /* HIRQ: CMOK and DCHG among the flags set */
    *host_ref16(0x25890018u) = 0x2600;              /* CR1: periodic, NODISC: the image has gone */
    if (!setjmp(done)) {
        int r = satiator_return();
        printf("ret %d com %02x\n", r, (unsigned)smpc[0x1F]);
    }
    return 0;
}
