# Every hook's build, included by patches/<game>/Makefile after it sets HOOK_CFLAGS (and TEXT2 for a hook in two
# spaces). Runs inside the toolchain image (build-hook.sh). HARNESS=1: the rig's mailbox hook into build-harness/.
SATURN_SDK_ROOT ?= /opt/saturn-sdk
CC      = $(SATURN_SDK_ROOT)/bin/sh-elf-gcc
OBJCOPY = $(SATURN_SDK_ROOT)/bin/sh-elf-objcopy
OBJDUMP = $(SATURN_SDK_ROOT)/bin/sh-elf-objdump
NM      = $(SATURN_SDK_ROOT)/bin/sh-elf-nm
CFLAGS  = -m2 $(HOOK_CFLAGS) -Os -fomit-frame-pointer -ffreestanding -ffunction-sections -fdata-sections -Wall -Wextra \
          -fno-common -fno-tree-loop-distribute-patterns -I../common $(if $(HARNESS),-DHARNESS) $(if $(DIAG),-DDIAG)
B       = build$(if $(HARNESS),-harness)

all: $(B)/hook.bin

$(B)/hook.o: hook.c $(wildcard ../common/*.h)
	mkdir -p $(B)
	$(CC) $(CFLAGS) -c $< -o $@

$(B)/hook.elf: $(B)/hook.o hook.ld
	$(CC) -m2 -nostdlib -nostartfiles -T hook.ld $< -o $@ -lgcc

$(B)/hook.bin: $(B)/hook.elf
ifdef TEXT2
	$(OBJCOPY) -j .text -j .data -O binary $< $(B)/tail.bin
	$(OBJCOPY) -j .text2 -O binary $< $(B)/text2.bin
	cat $(B)/tail.bin $(B)/text2.bin > $@
else
	$(OBJCOPY) -O binary -R .bss $< $@
endif
	$(OBJDUMP) -d $< > $(B)/hook.lst
	$(NM) -n $< > $(B)/hook.sym

clean:
	rm -rf $(B)
