/* labclk_io.h - test_lab's LabClk: labclk.c's registers as host bytes (its LAB_IO), included before it. */
#include <stdint.h>
extern volatile uint8_t lab_host_io[16];
#define LAB_IO(a) lab_host_io[(a) & 15]
/* the SCU: clabclk_main.c's VBlank-IN mask, its latch (IST) and the handler the BIOS calls */
#define LAB_BIOS
void lab_host_set_int(uint32_t v, void (*f)(void));
void* lab_host_get_int(uint32_t v);
void lab_host_chg_mask(uint32_t keep, uint32_t set);
void lab_host_ist(uint32_t keep);
#define BIOS_SET_SCU_INT  lab_host_set_int
#define BIOS_GET_SCU_INT  lab_host_get_int
#define BIOS_CHG_SCU_MASK lab_host_chg_mask
#define SCU_IST_KEEP(m)   lab_host_ist(m)
