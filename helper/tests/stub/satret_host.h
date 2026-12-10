/* satret.c on the host (test_satret): registers are csatret_main.c's bytes; SR, SYS_EXECDMP and the jump are logged. */
#include <stdint.h>
volatile uint8_t* host_ref8(uint32_t a);
volatile uint16_t* host_ref16(uint32_t a);
uint32_t host_r32(uint32_t a);
void host_sr(uint32_t v);
void host_jump(uint32_t a);

#define REG8(a)    (*host_ref8(a))
#define REG16(a)   (*host_ref16(a))
#define REG32(a)   host_r32(a)
#define SR_GET(sr) ((sr) = 0)
#define SR_SET(sr) host_sr(sr)
#define JUMP(a)    host_jump(a)
#undef SATC_HIRQ
#define SATC_HIRQ  (*host_ref16(0x25890008u))
#undef SATC_CR
#define SATC_CR(n) (*host_ref16(0x25890018u + 4u * (n)))
