# Every hook's build, included by patches/<game>/Makefile after it sets HOOK_CFLAGS (and TEXT2 for a hook in two
# spaces, HOOK_OBJS and HOOK_ASFLAGS for assembler objects, HOOK_BIN for objcopy's sections). Runs inside the
# toolchain image (build-hook.sh). HARNESS=1: the rig's mailbox hook into build-harness/. PROBE=1: the lag probe
# (lsnet.h LS_LAG_PROBE) into build-probe/ (build-harness-probe/), never a release build.
SATURN_SDK_ROOT ?= /opt/saturn-sdk
CC      = $(SATURN_SDK_ROOT)/bin/sh-elf-gcc
OBJCOPY = $(SATURN_SDK_ROOT)/bin/sh-elf-objcopy
OBJDUMP = $(SATURN_SDK_ROOT)/bin/sh-elf-objdump
NM      = $(SATURN_SDK_ROOT)/bin/sh-elf-nm
CFLAGS  = -m2 $(HOOK_CFLAGS) -Os -fomit-frame-pointer -ffreestanding -ffunction-sections -fdata-sections -Wall -Wextra \
          -fno-common -fno-tree-loop-distribute-patterns -I../common $(if $(HARNESS),-DHARNESS) $(if $(DIAG),-DDIAG) \
          $(if $(PROBE),-DLS_LAG_PROBE)
B       = build$(if $(HARNESS),-harness)$(if $(PROBE),-probe)
HOOK_BIN ?= -R .bss
OBJS    = $(B)/hook.o $(addprefix $(B)/,$(HOOK_OBJS))

all: $(B)/hook.bin

$(B)/hook.o: hook.c $(wildcard *.h) $(wildcard ../common/*.h)
	mkdir -p $(B)
	$(CC) $(CFLAGS) -c $< -o $@

$(B)/%.o: %.S
	mkdir -p $(B)
	$(CC) -m2 $(HOOK_ASFLAGS) -c $< -o $@

$(B)/hook.elf: $(OBJS) hook.ld
	$(CC) -m2 -nostdlib -nostartfiles -T hook.ld $(OBJS) -o $@ -lgcc

$(B)/hook.bin: $(B)/hook.elf
ifdef TEXT2
	$(OBJCOPY) -j .text -j .data -O binary $< $(B)/tail.bin
	$(OBJCOPY) -j .text2 -O binary $< $(B)/text2.bin
	cat $(B)/tail.bin $(B)/text2.bin > $@
else
	$(OBJCOPY) -O binary $(HOOK_BIN) $< $@
endif
	$(OBJDUMP) -d $< > $(B)/hook.lst
	$(NM) -n $< > $(B)/hook.sym

clean:
	rm -rf $(B)
