# Runs inside the lobby-saturn-build image (see build.sh). HARNESS=1 builds harness.py's hook into build-harness/.
SATURN_SDK_ROOT ?= /opt/saturn-sdk
CC      = $(SATURN_SDK_ROOT)/bin/sh-elf-gcc
OBJCOPY = $(SATURN_SDK_ROOT)/bin/sh-elf-objcopy
OBJDUMP = $(SATURN_SDK_ROOT)/bin/sh-elf-objdump
NM      = $(SATURN_SDK_ROOT)/bin/sh-elf-nm
# -mhitachi: the game (Hitachi SHC) keeps MACL across calls, and the hook runs inside its vblank interrupt.
CFLAGS  = $(if $(DIAG),-DDIAG) $(if $(HARNESS),-DHARNESS) -m2 -mhitachi -Os -fomit-frame-pointer -ffreestanding -ffunction-sections -fdata-sections -Wall -Wextra -fno-common
B       = build$(if $(HARNESS),-harness)

all: $(B)/hook.bin

$(B)/hook.o: hook.c
	mkdir -p $(B)
	$(CC) $(CFLAGS) -c $< -o $@

$(B)/hook.elf: $(B)/hook.o hook.ld
	$(CC) -m2 -nostdlib -nostartfiles -T hook.ld $< -o $@ -lgcc

$(B)/hook.bin: $(B)/hook.elf
	$(OBJCOPY) -O binary -R .bss $< $@
	$(OBJDUMP) -d $< > $(B)/hook.lst
	$(NM) -n $< > $(B)/hook.sym

clean:
	rm -rf $(B)
