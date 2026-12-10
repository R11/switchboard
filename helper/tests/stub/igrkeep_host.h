/* igrkeep.c on the host (test_igrkeep, test_igrdiag): memory reads are the test's; igr_restore's cell a fixed address. */
#include <stdint.h>
uint32_t host_r32(uint32_t a);
volatile uint8_t* host_reg8(uint32_t a);
#define REG32(a) host_r32(a)
#define REG8(a) (*host_reg8(a))
#define IGR_RESTORE_CELL 0x0600AB00u
