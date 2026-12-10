/* igrkeep.c on the host (test_igrkeep): memory reads are cigrkeep_main.c's; igr_restore's cell a fixed address. */
#include <stdint.h>
uint32_t host_r32(uint32_t a);
#define REG32(a) host_r32(a)
#define IGR_RESTORE_CELL 0x0600AB00u
