# patches/common/hook.mk; the library image takes the sections RC2's stub copies. build/hook.s: test_wc2.py refuses
# any multiply or MACH/MACL in the compiler's own assembly (the glue may keep MACL across a call; -mhitachi too).
HOOK_CFLAGS = -mhitachi -Wno-unused-parameter
HOOK_BIN = -j .hdr -j .table -j .fixed -j .text -j .data
include ../common/hook.mk

all: $(B)/hook.s

$(B)/hook.s: hook.c $(wildcard *.h) $(wildcard ../common/*.h)
	mkdir -p $(B)
	$(CC) $(CFLAGS) -S $< -o $@
