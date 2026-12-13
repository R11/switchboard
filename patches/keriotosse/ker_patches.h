/* ker_patches.h: RAM patches of each module, KP(addr, width, orig, value), applied only when every entry reads orig or
 * value (width 4: literal-pool words, 2: instructions). test_k4p.py reads the @table / @end markers. */
#ifndef KER_PATCHES_H
#define KER_PATCHES_H

#define KP(a, w, o, v) { (a), (o), (u32)(v), (w) }

/* CHEK retains its initialization, flags and exit cleanup. Only the static
 * TrueMotion trademark presentation call is omitted. Its delay slot is NOP. */
/* @table ker_chek_splash_skip /CHEK.BIN 0x0601D000 */
static const struct ker_patch ker_chek_splash_skip[] = {
    KP(0x0601D070, 2, 0x410B, 0x0009),
};
/* @end */

#define KV_SYNCH   ((u32)ker_synch)
#define KV_PERPTR  ((u32)&ker_per_ptr)
#define KV_PC1     ((u32)&ker_pc1)
#define KV_ZERO8   ((u32)&ker_zero8)
#define KV_LOAD    ((u32)ker_load_wrap)
#define KV_SLINIT  ((u32)ker_slinit_wrap)
#define KV_MENUBUP ((u32)ker_menu_bup_wrap)
#define KV_BUPNOOP ((u32)ker_bup_msg_noop)
#define KV_CDSTAT  ((u32)ker_cdstat_wrap)
#define KV_CDPLAY  ((u32)ker_cdplay_wrap)
#define KV_SELSYNC ((u32)ker_sel_synch)
#define KV_SELWRAP ((u32)ker_select_wrap)
#define KV_ATAN2   ((u32)ker_atan2_thunk)
#define KV_G5RAND  ((u32)ker_g5_rand)
#define KV_SAVEWRAP ((u32)ker_menu_save_wrap)

/* H9: K10a's load barrier trampoline on the kernel load routine (not applied in lockstep); ker_load_orig replays the
 * displaced pushes. */
/* @table ker_boot /0 0x06004000 */
static const struct ker_patch ker_boot[] = {
    KP(0x06004BF0, 4, 0x2FE64F22, KV_LOAD),      /* literal: ker_load_wrap */
    KP(0x06004BEC, 4, 0x2FA62FB6, 0x00090009),   /* nop (jmp delay slot); nop */
    KP(0x06004BE8, 4, 0x2F862F96, 0xD001402B),   /* mov.l @(0x06004BF0),r0; jmp @r0 */
};
/* @end */

/* Online only, at the session start. */
/* @table ker_kernel_online /0 0x06004000 */
static const struct ker_patch ker_kernel_online[] = {
    KP(0x06012194, 2, 0xB06C, 0x0009),           /* H5: bsr slRandom in _slSynch -> nop */
    KP(0x06004448, 4, 0x06013042, KV_ZERO8),     /* blanking fn 0x06004390 sees Per_Connect1 = 0:
                                                    local reset/debug combos off online */
};
/* @end */

/* Online cold boot to the VS select (ker_logic.h KER_LOGO_NEXT): the kernel's
 * module-list pointer 6 (table 0x06016CF8, read only by the main loop via
 * pool 0x060042EC) -> list 5 (MENU.SPR + MENU.BIN) for the first entry. */
/* @table ker_cold_vs /0 0x06004000 */
static const struct ker_patch ker_cold_vs[] = {
    KP(0x06016D10, 4, 0x06016B88, 0x06016B70),
};
/* @end */
/* ...and back at that dispatch (not an @table: its orig is the patched value) */
static const struct ker_patch ker_cold_vs_restore[] = {
    KP(0x06016D10, 4, 0x06016B70, 0x06016B88),
};

/* AR 36018BA8 0005 equivalent, always (online and offline): the 5 MENU
 * readers of the unlock byte 0x06018BA8 load 5 instead (mov.b @r1,r1 ->
 * mov #5,r1). Nothing is written to the save record. */
/* @table ker_menu_always /MENU.BIN 0x0601D000 */
static const struct ker_patch ker_menu_always[] = {
    KP(0x0601FEDA, 2, 0x6110, 0xE105),
    KP(0x0601FEFC, 2, 0x6110, 0xE105),
    KP(0x060202E4, 2, 0x6110, 0xE105),
    KP(0x06020B0E, 2, 0x6110, 0xE105),
    KP(0x06021348, 2, 0x6110, 0xE105),
    KP(0x06020B12, 2, 0x7D03, 0x7D04),           /* VS stage count: unlock + 3 -> + 4, so 9 with GAME9 (stage 8 ->
                                                    module 19; MENU 0x06020F74 returns stage + 11) */
};
/* @end */

/* @table ker_menu_online /MENU.BIN 0x0601D000 */
static const struct ker_patch ker_menu_online[] = {
    KP(0x0601DCD4, 4, 0x0601217A, KV_SYNCH),
    KP(0x0601DE44, 4, 0x0601217A, KV_SYNCH),
    KP(0x0601E7DC, 4, 0x0601217A, KV_SYNCH),
    KP(0x0601E8B4, 4, 0x0601217A, KV_SYNCH),
    KP(0x0601EB38, 4, 0x0601217A, KV_SYNCH),
    KP(0x0601ECF4, 4, 0x0601217A, KV_SYNCH),
    KP(0x0601F67C, 4, 0x0601217A, KV_SYNCH),
    KP(0x0601F718, 4, 0x0601217A, KV_SYNCH),
    KP(0x0601F940, 4, 0x0601217A, KV_SYNCH),
    KP(0x0601FA28, 4, 0x0601217A, KV_SYNCH),
    KP(0x0601FDC0, 4, 0x0601217A, KV_SYNCH),
    KP(0x0601FFB0, 4, 0x0601217A, KV_SYNCH),
    KP(0x06020850, 4, 0x0601217A, KV_SELSYNC),   /* VS select loop: + timer expiry (ker_sel_frame) */
    KP(0x06020AD0, 4, 0x0601217A, KV_SYNCH),
    KP(0x06020E00, 4, 0x0601217A, KV_SYNCH),
    KP(0x06020FC4, 4, 0x0601217A, KV_SYNCH),
    KP(0x06021244, 4, 0x0601217A, KV_SYNCH),
    KP(0x060215A8, 4, 0x0601217A, KV_SYNCH),
    KP(0x060216E0, 4, 0x0601217A, KV_SYNCH),
    KP(0x0602174C, 4, 0x0601217A, KV_SYNCH),
    KP(0x06021C5C, 4, 0x0601217A, KV_SYNCH),
    KP(0x0601D92C, 4, 0x0601303C, KV_PERPTR),    /* builder 0x0601D8C0 */
    KP(0x0601D978, 4, 0x0601303C, KV_PERPTR),    /* slot refill 0x0601D934 */
    KP(0x0601DA18, 4, 0x0601303C, KV_PERPTR),    /* any-pad 0x0601D97C */
    KP(0x06021C58, 4, 0x0601303C, KV_PERPTR),    /* 0x06021BC4 / 0x06021BDA */
    KP(0x0601D928, 4, 0x06013042, KV_PC1),
    KP(0x0601DA14, 4, 0x06013042, KV_PC1),
    KP(0x0602041C, 4, 0x06013042, KV_PC1),
    KP(0x0601D240, 4, 0x0600AE7C, KV_SLINIT),    /* MENU entry re-init -> VBL vector re-install */
    KP(0x0601D24C, 4, 0x06021778, KV_MENUBUP),   /* MENU entry BUP/record -> the host's record or defaults */
    KP(0x06021908, 4, 0x06021B58, KV_BUPNOOP),   /* bad-save dialog (3 sites in 0x06021854) -> no-op */
    KP(0x06021850, 2, 0x5345, 0x534F),           /* save name KERIOTOSSE0 -> KERIOTOSSO0: the online save */
    KP(0x0601F6A8, 4, 0x06021924, KV_SAVEWRAP),  /* record writer callers -> the host's console writes */
    KP(0x0601FDF4, 4, 0x06021924, KV_SAVEWRAP),
    KP(0x06021B48, 4, 0x06021924, KV_SAVEWRAP),
    KP(0x06021A60, 4, 0x06021B58, KV_BUPNOOP),   /* the writer's failure dialog -> no-op */
    KP(0x06020948, 4, 0x06009F10, KV_CDSTAT),    /* CD status in 0x06020854 -> deterministic answer */
    KP(0x0601F344, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
    KP(0x06020944, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
    KP(0x06020FB0, 4, 0x060202C4, KV_SELWRAP),   /* VS flow's select call -> lock scope */
    KP(0x06020404, 2, 0x0258, 0x0708),           /* select timer init 600 -> 1800 frames (60 s) */
    KP(0x060204EE, 2, 0x0258, 0x0708),           /* timer re-arm when nothing is hovered */
    KP(0x060204EC, 2, 0x0257, 0x0707),           /* "timer just re-armed" test (> init - 1) */
    KP(0x0602048A, 2, 0x8D02, 0xA002),           /* CPU fill at 0: bt/s (wait for +20 == 0) -> bra */
};
/* @end */

/* @table ker_story_online /STORY.BIN 0x0601D000 */
static const struct ker_patch ker_story_online[] = {
    KP(0x0601D1FC, 4, 0x0601217A, KV_SYNCH),
    KP(0x06063930, 4, 0x0601217A, KV_SYNCH),
    KP(0x0606392C, 4, 0x0601303C, KV_PERPTR),    /* "press A/C/Start" wait 0x06063898 */
};
/* @end */

/* GAME1-8: shared slSynch pool (main loop 0x0601D170, init 0x0601D0DE);
 * pad reader Per_Connect1 test and the record-0 reader differ per module. */
/* @table ker_game1_online /GAME1.BIN 0x0601D000 */
static const struct ker_patch ker_game1_online[] = {
    KP(0x0601D1E4, 4, 0x0601217A, KV_SYNCH),
    KP(0x060266B0, 4, 0x0601303C, KV_PERPTR),
    KP(0x0601E368, 4, 0x06013042, KV_PC1),
    KP(0x0601D7B8, 4, 0x06009F10, KV_CDSTAT),    /* music fn CD status */
    KP(0x0601D7B4, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
    KP(0x0601DFFC, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
    KP(0x0601E028, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
#ifdef KER_ATAN2_FIX
    KP(0x06034A50, 4, 0x44118D02, 0xC702D101),   /* atan2(0,0) fix: mova @(atan2+0xC),r0; mov.l @(L1),r1 */
    KP(0x06034A54, 4, 0xE100644B, 0x412B0009),   /* jmp @r1; nop */
    KP(0x06034A58, 4, 0xE1044511, KV_ATAN2),     /* L1: ker_atan2_thunk */
#endif
};
/* @end */
/* @table ker_game2_online /GAME2.BIN 0x0601D000 */
static const struct ker_patch ker_game2_online[] = {
    KP(0x0601D1E4, 4, 0x0601217A, KV_SYNCH),
    KP(0x06026828, 4, 0x0601303C, KV_PERPTR),
    KP(0x0601E350, 4, 0x06013042, KV_PC1),
    KP(0x0601D7A0, 4, 0x06009F10, KV_CDSTAT),    /* music fn CD status */
    KP(0x0601D79C, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
    KP(0x0601DFE4, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
    KP(0x0601E010, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
#ifdef KER_ATAN2_FIX
    KP(0x06034B70, 4, 0x44118D02, 0xC702D101),   /* atan2(0,0) fix: mova @(atan2+0xC),r0; mov.l @(L1),r1 */
    KP(0x06034B74, 4, 0xE100644B, 0x412B0009),   /* jmp @r1; nop */
    KP(0x06034B78, 4, 0xE1044511, KV_ATAN2),     /* L1: ker_atan2_thunk */
#endif
};
/* @end */
/* @table ker_game3_online /GAME3.BIN 0x0601D000 */
static const struct ker_patch ker_game3_online[] = {
    KP(0x0601D1E4, 4, 0x0601217A, KV_SYNCH),
    KP(0x06026BD0, 4, 0x0601303C, KV_PERPTR),
    KP(0x0601E37C, 4, 0x06013042, KV_PC1),
    KP(0x0601D7A0, 4, 0x06009F10, KV_CDSTAT),    /* music fn CD status */
    KP(0x0601D79C, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
    KP(0x0601E010, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
    KP(0x0601E03C, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
#ifdef KER_ATAN2_FIX
    KP(0x06034EF0, 4, 0x44118D02, 0xC702D101),   /* atan2(0,0) fix: mova @(atan2+0xC),r0; mov.l @(L1),r1 */
    KP(0x06034EF4, 4, 0xE100644B, 0x412B0009),   /* jmp @r1; nop */
    KP(0x06034EF8, 4, 0xE1044511, KV_ATAN2),     /* L1: ker_atan2_thunk */
#endif
};
/* @end */
/* @table ker_game4_online /GAME4.BIN 0x0601D000 */
static const struct ker_patch ker_game4_online[] = {
    KP(0x0601D1E4, 4, 0x0601217A, KV_SYNCH),
    KP(0x06026D6C, 4, 0x0601303C, KV_PERPTR),
    KP(0x0601E494, 4, 0x06013042, KV_PC1),
    KP(0x0601D7A0, 4, 0x06009F10, KV_CDSTAT),    /* music fn CD status */
    KP(0x0601D79C, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
    KP(0x0601E128, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
    KP(0x0601E154, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
#ifdef KER_ATAN2_FIX
    KP(0x06035090, 4, 0x44118D02, 0xC702D101),   /* atan2(0,0) fix: mova @(atan2+0xC),r0; mov.l @(L1),r1 */
    KP(0x06035094, 4, 0xE100644B, 0x412B0009),   /* jmp @r1; nop */
    KP(0x06035098, 4, 0xE1044511, KV_ATAN2),     /* L1: ker_atan2_thunk */
#endif
};
/* @end */
/* @table ker_game5_online /GAME5.BIN 0x0601D000 */
static const struct ker_patch ker_game5_online[] = {
    KP(0x0601D1E4, 4, 0x0601217A, KV_SYNCH),
    KP(0x06027084, 4, 0x0601303C, KV_PERPTR),
    KP(0x0601E5C0, 4, 0x06013042, KV_PC1),
    KP(0x0601D7A0, 4, 0x06009F10, KV_CDSTAT),    /* music fn CD status */
    KP(0x0601D79C, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
    KP(0x0601E254, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
    KP(0x0601E280, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
#ifdef KER_R1_FIX
    KP(0x0602260C, 4, 0x06012270, KV_G5RAND),    /* K11: VBL hook slRandom (loader 0x060225C0) -> private LCG */
    KP(0x060226D0, 4, 0x06012270, KV_G5RAND),    /* K11: VBL hook slRandom (loader 0x06022670) -> private LCG */
#endif
#ifdef KER_ATAN2_FIX
    KP(0x060353BC, 4, 0x44118D02, 0xC702D101),   /* atan2(0,0) fix: mova @(atan2+0xC),r0; mov.l @(L1),r1 */
    KP(0x060353C0, 4, 0xE100644B, 0x412B0009),   /* jmp @r1; nop */
    KP(0x060353C4, 4, 0xE1044511, KV_ATAN2),     /* L1: ker_atan2_thunk */
#endif
};
/* @end */
/* @table ker_game6_online /GAME6.BIN 0x0601D000 */
static const struct ker_patch ker_game6_online[] = {
    KP(0x0601D1E4, 4, 0x0601217A, KV_SYNCH),
    KP(0x06026C58, 4, 0x0601303C, KV_PERPTR),
    KP(0x0601E364, 4, 0x06013042, KV_PC1),
    KP(0x0601D798, 4, 0x06009F10, KV_CDSTAT),    /* music fn CD status */
    KP(0x0601D794, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
    KP(0x0601DFF8, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
    KP(0x0601E024, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
#ifdef KER_ATAN2_FIX
    KP(0x06034F90, 4, 0x44118D02, 0xC702D101),   /* atan2(0,0) fix: mova @(atan2+0xC),r0; mov.l @(L1),r1 */
    KP(0x06034F94, 4, 0xE100644B, 0x412B0009),   /* jmp @r1; nop */
    KP(0x06034F98, 4, 0xE1044511, KV_ATAN2),     /* L1: ker_atan2_thunk */
#endif
};
/* @end */
/* @table ker_game7_online /GAME7.BIN 0x0601D000 */
static const struct ker_patch ker_game7_online[] = {
    KP(0x0601D1E4, 4, 0x0601217A, KV_SYNCH),
    KP(0x06026530, 4, 0x0601303C, KV_PERPTR),
    KP(0x0601E37C, 4, 0x06013042, KV_PC1),
    KP(0x0601D7BC, 4, 0x06009F10, KV_CDSTAT),    /* music fn CD status */
    KP(0x0601D7B8, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
    KP(0x0601E010, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
    KP(0x0601E03C, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
#ifdef KER_ATAN2_FIX
    KP(0x060349B0, 4, 0x44118D02, 0xC702D101),   /* atan2(0,0) fix: mova @(atan2+0xC),r0; mov.l @(L1),r1 */
    KP(0x060349B4, 4, 0xE100644B, 0x412B0009),   /* jmp @r1; nop */
    KP(0x060349B8, 4, 0xE1044511, KV_ATAN2),     /* L1: ker_atan2_thunk */
#endif
};
/* @end */
/* @table ker_game8_online /GAME8.BIN 0x0601D000 */
static const struct ker_patch ker_game8_online[] = {
    KP(0x0601D1E4, 4, 0x0601217A, KV_SYNCH),
    KP(0x06026CCC, 4, 0x0601303C, KV_PERPTR),
    KP(0x0601E368, 4, 0x06013042, KV_PC1),
    KP(0x0601D7A0, 4, 0x06009F10, KV_CDSTAT),    /* music fn CD status */
    KP(0x0601D79C, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
    KP(0x0601DFFC, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
    KP(0x0601E028, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
#ifdef KER_ATAN2_FIX
    KP(0x06034FF0, 4, 0x44118D02, 0xC702D101),   /* atan2(0,0) fix: mova @(atan2+0xC),r0; mov.l @(L1),r1 */
    KP(0x06034FF4, 4, 0xE100644B, 0x412B0009),   /* jmp @r1; nop */
    KP(0x06034FF8, 4, 0xE1044511, KV_ATAN2),     /* L1: ker_atan2_thunk */
#endif
};
/* @end */
/* GAME9: own loop (slSynch pools 0x0601D268 init, 0x0601D39C loop); its pad
 * binder 0x0601D670 gives the FIRST id==2 record to player 0 only. */
/* @table ker_game9_online /GAME9.BIN 0x0601D000 */
static const struct ker_patch ker_game9_online[] = {
    KP(0x0601D268, 4, 0x0601217A, KV_SYNCH),
    KP(0x0601D39C, 4, 0x0601217A, KV_SYNCH),
    KP(0x0601D6CC, 4, 0x0601303C, KV_PERPTR),
    KP(0x0601E6CC, 4, 0x06013042, KV_PC1),
    KP(0x0601D824, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
    KP(0x0601D850, 4, 0x0600A8E0, KV_CDPLAY),    /* CD-DA play -> arm countdown */
#ifdef KER_ATAN2_FIX
    KP(0x0602A908, 4, 0x44118D02, 0xC702D101),   /* atan2(0,0) fix: mova @(atan2+0xC),r0; mov.l @(L1),r1 */
    KP(0x0602A90C, 4, 0xE100644B, 0x412B0009),   /* jmp @r1; nop */
    KP(0x0602A910, 4, 0xE1044511, KV_ATAN2),     /* L1: ker_atan2_thunk */
#endif
};
/* @end */

#define KER_N(t) (sizeof(t) / sizeof((t)[0]))

#endif
