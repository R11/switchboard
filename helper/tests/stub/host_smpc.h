/* smpcpad.c on the host (test_combo): the SMPC registers are this array, indexed from 0x20100000. */
#include <stdint.h>
extern volatile uint8_t host_smpc[0x80];
