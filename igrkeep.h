/* igrkeep.h - keep Aether's in-game-reset stub across a game launch (xos_launch), which copies the game's IP over it. */
#ifndef IGRKEEP_H
#define IGRKEEP_H
#include <stdint.h>

#define IGR_EXECDMP_CELL 0x0600026Cu   /* SYS_EXECDMP: Aether points it at its guard (menu/launcher/igr.h) */
#define IGR_GUARD_ADDR   0x060003C0u
#define IGR_STUB_ADDR    0x06002800u   /* the sealed stub, to OM_IGR_STUB_END 0x06002D48 */
#define IGR_STUB_LONGS   0x152u
#define IGR_SEAL         0xFFFFFFA5u   /* the guard enters the stub only while its longs sum to this */
#define IGR_FLD          0x00200000u   /* xos_launch's cell: FLD_KNL, whose first long is its read */

/* At startup, before anything can touch the stub: copies it when the guard is installed and the seal holds; 1 = kept. */
int igr_keep(void);
/* The IP's read cell (0x06002270, the address of the read's pointer) for a launch whose cell is `read`: a pointer to
 * igr_restore while a stub is kept and `read` is IGR_FLD, else `read`. igr_restore puts the stub back after the
 * security code's logo, sets the cell to IGR_FLD and jumps to *(IGR_FLD). */
uint32_t igr_read_vector(uint32_t read);

extern uint32_t igr_stub_copy[IGR_STUB_LONGS];
extern uint32_t igr_kept;
void igr_restore(void);
extern void (*const igr_restore_ptr)(void);

#endif
