/* labclk_io.h - test_lab's LabClk: labclk.c's registers as host bytes (its LAB_IO), included before it. */
#include <stdint.h>
extern volatile uint8_t lab_host_io[16];
#define LAB_IO(a) lab_host_io[(a) & 15]
