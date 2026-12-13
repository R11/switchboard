# patches/common/hook.mk, with K10a's ker_asm.S. -mhitachi: the game (Hitachi SHC) keeps MACL across calls; the hook
# also saves MACH/MACL at every entry (ker_abi.h). KER_ATAN2_FIX: K10a's atan2(0,0) fix; KER_R1_FIX: K11's GAME5 fix.
# TEXT2: hook_boot in KERIIP.BIN's tail; build/hook.bin is .text+.data then .text2 (mkker4.py splits it by hook.sym).
HOOK_CFLAGS  = -mhitachi -Wno-unused-const-variable -DKER_ATAN2_FIX -DKER_R1_FIX
HOOK_OBJS    = ker_asm.o
HOOK_ASFLAGS = -DKER_ATAN2_FIX -DKER_R1_FIX
TEXT2 = 1
include ../common/hook.mk
