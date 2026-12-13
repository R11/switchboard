/* keriotosse.h: Keriotosse! (Japan) addresses and the hook's entry points; the addresses are the user's K10a XBAND
 * port's, measured from the retail disc (whose files K10a carries unchanged). */
#ifndef KER_KERIOTOSSE_H
#define KER_KERIOTOSSE_H

typedef unsigned char  u8;
typedef unsigned short u16;
typedef unsigned int   u32;

#include "ker_logic.h"

#define XB_CT(a) ((u32)(a) | 0x20000000UL)   /* cache-through alias (SH7604 address map) */

/* ---- kernel /0 (loaded at 0x06004000) ---- */
#define KER_EARLY_INIT   0x0600B024UL  /* 1st call of the kernel (0x06004070), SR = 0xF0 */
#define KER_SLINITSYS    0x0600AE7CUL  /* slInitSystem-like init (main 0x06004240, MENU 0x0601D040) */
#define KER_SLSYNCH      0x0601217AUL  /* _slSynch */
#define KER_SLRANDOM     0x06012270UL  /* slRandom: s = s*0x41C64E6D + 0x3039 */
#define KER_SLINTFUNC    0x06012570UL  /* slIntFunction: *(GBR+0x14) = fn */
#define KER_MODULE       0x0601D000UL  /* every module's entry */
#define KER_SMPC_PP      0x0601303CUL  /* &Smpc_Peripheral (-> 30 x 24 B records) */
#define KER_PTRTBL       0x06017D30UL  /* PerDigital *[4], NULL = CPU player */
#define KER_SAVE_REC     0x06018BA0UL  /* the 92-byte save record */
#define KER_SAVE_LEN     92
#define KER_SAVE_DEFAULTS 0x0603F94CUL /* MENU's defaults table (the native fallback copy at 0x060217AE) */
#define KER_FLAGS        0x06018C00UL  /* bit 0x20: save writers skip (MENU 0x06021934, STORY 0x06063608) */
#define KER_MODIDX       0x06018C01UL  /* module list index 0..19 (table 0x06016CF8) */
#define KER_RNG          0x060FFF3CUL  /* slRandom state, GBR+0x33C */
#define KER_CDSTAT       0x06009F10UL  /* CD-block status query; byte @buf == 1 tested */
#define KER_CDPLAY       0x0600A8E0UL  /* CD-DA play (CdcPly *) */
#define KER_SGL_VPF      0x060FFC12UL  /* GBR+0x12: VBLs per SGL frame */
#define KER_MENU_BUPINIT 0x06021778UL  /* MENU entry: BUP_Init + dir search + record load/defaults */
#define KER_VS_SELECT    0x060202C4UL  /* MENU: the VS character select */
#define KER_SEL_CHARS    0x06018BFCUL  /* chosen character per player (u8[4]) */
#define KER_SHL          0x0600BB88UL  /* kernel: r4 << r5 */
#define KER_MENU_WRITER  0x06021924UL  /* MENU: the record writer (BUP_Write of KERIOTOSSE0; skips on flag 0x20) */
#define KER_KERNEL       0x06004000UL  /* the kernel /0's load address and entry (the retail IP's first read) */
#define KER_IMAGE_SRC    0x060170E8UL  /* /KERI/0 past the retail kernel (78,056 bytes): the hook image */

#define KER_FLAG_NOSAVE  0x20u

_Static_assert(sizeof(struct ker_perdig) == 24, "SL_DEF.H PerDigital is 24 B");
#define KER_NREC 30
#define KER_PER_ID_STNPAD 0x02
#define KER_PER_ID_NONE   0xFF

_Static_assert(sizeof(struct ker_patch) == 16, "4 x 32-bit");

/* entry points (kernel pool words and ker_patches.h values) */
void ker_early_init(void);
void ker_main_top(void *fn);
void ker_dispatch(void);
void ker_synch(void);
u32  ker_slinit_wrap(u32 a0, u32 a1, u32 a2);
void ker_menu_bup_wrap(void);
u32  ker_menu_save_wrap(void);
void hook_boot(void);
void ker_bup_msg_noop(u32 kind);
u32  ker_cdstat_wrap(u32 buf);
u32  ker_cdplay_wrap(u32 ply);
u32  ker_load_orig(u32 id, u32 ofs, u32 buf, u32 size);   /* ker_asm.S */
void ker_sel_synch(void);                                  /* ker_asm.S */
void ker_atan2_thunk(void);                                /* ker_asm.S: K10a atan2(0,0) fix */
u32  ker_g5_rand(void);                                   /* ker_asm.S: K11 R1, GAME5 VBL hook's private slRandom */
void ker_sel_frame(kl_u32 *loc);
u32  ker_select_wrap(void);
u32  ker_load_wrap(u32 a0, u32 a1, u32 a2, u32 a3);

extern void *ker_per_ptr;
extern u8 ker_pc1;
extern u8 ker_zero8;
extern struct ker_perdig ker_rec[KER_NREC];

#endif
