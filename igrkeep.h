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

/* No Aether guard (a disc booted from anything else, #20): writes IGR_LITE_MARK, its complement and igr_lite_stub (SMPC
 * SYSRES) at the guard's home, where lsnet.h's ls_sysres finds the mark and calls the stub. Never over the guard. */
#define IGR_LITE_MARK 0x4C495445u      /* lsnet.h LS_LITE_MARK */
#define IGR_LITE_STUB_LONGS 14u        /* with the mark, the guard's whole home: 0x060003C0-0x060003FF */
extern const uint32_t igr_lite_stub[IGR_LITE_STUB_LONGS];
int igr_lite_mark(void);

extern uint32_t igr_stub_copy[IGR_STUB_LONGS];
extern uint32_t igr_kept;

/* The IGR diagnostic (patches/common/igrdiag.h): what igr_keep saw, its line ("IGR1") for the helper's call, and the
 * launch's ("IGR2": the read cell, the guard word, igr_restore_ptr, the copy's sum), sent raw on the UART. */
enum { IGR_WHY_KEPT = 0, IGR_WHY_NO_GUARD = 1, IGR_WHY_SEAL = 2 };
extern uint32_t igr_seen[4], igr_why;     /* seen: the word at IGR_EXECDMP_CELL, the home's sum, first and last long */
int  igr_diag_keep_line(char* out, uint32_t front);
void igr_diag_launch(void);
void igr_restore(void);
extern void (*const igr_restore_ptr)(void);

#endif
