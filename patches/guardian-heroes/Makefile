# Runs inside the lobby-saturn-build image (see build.sh).
SATURN_SDK_ROOT ?= /opt/saturn-sdk
CC      = $(SATURN_SDK_ROOT)/bin/sh-elf-gcc
OBJCOPY = $(SATURN_SDK_ROOT)/bin/sh-elf-objcopy
OBJDUMP = $(SATURN_SDK_ROOT)/bin/sh-elf-objdump
NM      = $(SATURN_SDK_ROOT)/bin/sh-elf-nm
# -mhitachi: the game (Hitachi SHC) keeps MACL across calls, and the hook runs inside its vblank interrupts.
CFLAGS  = -m2 -mhitachi -Os -fomit-frame-pointer -ffreestanding -ffunction-sections -fdata-sections -Wall -Wextra -fno-common -fno-tree-loop-distribute-patterns

all: build/hook.bin

build/hook.o: hook.c
	mkdir -p build
	$(CC) $(CFLAGS) -c $< -o $@

build/hook.elf: build/hook.o hook.ld
	$(CC) -m2 -nostdlib -nostartfiles -T hook.ld $< -o $@ -lgcc

build/hook.bin: build/hook.elf
	$(OBJCOPY) -O binary $< $@
	$(OBJDUMP) -d $< > build/hook.lst
	$(NM) -n $< > build/hook.sym

clean:
	rm -rf build
