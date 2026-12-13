# patches/common/hook.mk; DIAG=1 builds the bench build into build/ (make clean all before a disc that ships).
# -mhitachi: the game (Hitachi SHC) keeps MACL across calls.
# TEXT2: hook_boot in TDDIP.BIN's tail; build/hook.bin is .text+.data then .text2 (mk3dd.py splits it by hook.sym).
HOOK_CFLAGS = -mhitachi -Wno-unused-const-variable
TEXT2 = 1
include ../common/hook.mk
