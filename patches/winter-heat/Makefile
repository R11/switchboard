# Runs inside the lobby-saturn-build image (see build.sh). HARNESS=1 builds rig/lsharness.py's hook into build-harness/.
SATURN_SDK_ROOT ?= /opt/saturn-sdk
CC      = $(SATURN_SDK_ROOT)/bin/sh-elf-gcc
OBJCOPY = $(SATURN_SDK_ROOT)/bin/sh-elf-objcopy
OBJDUMP = $(SATURN_SDK_ROOT)/bin/sh-elf-objdump
NM      = $(SATURN_SDK_ROOT)/bin/sh-elf-nm
CFLAGS  = -m2 -mhitachi -Os -fomit-frame-pointer -ffreestanding -ffunction-sections -fdata-sections -Wall -Wextra -fno-common -fno-tree-loop-distribute-patterns $(if $(HARNESS),-DHARNESS) $(if $(DIAG),-DDIAG)

B       = build$(if $(HARNESS),-harness)

all: $(B)/hook.bin

$(B)/hook.o: hook.c
	mkdir -p $(B)
	$(CC) $(CFLAGS) -c $< -o $@

$(B)/hook.elf: $(B)/hook.o hook.ld
	$(CC) -m2 -nostdlib -nostartfiles -T hook.ld $< -o $@ -lgcc

$(B)/hook.bin: $(B)/hook.elf
	$(OBJCOPY) -j .text -j .data -O binary $< $(B)/tail.bin
	$(OBJCOPY) -j .text2 -O binary $< $(B)/text2.bin
	cat $(B)/tail.bin $(B)/text2.bin > $@
	$(OBJDUMP) -d $< > $(B)/hook.lst
	$(NM) -n $< > $(B)/hook.sym

clean:
	rm -rf $(B)
