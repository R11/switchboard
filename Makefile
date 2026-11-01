# Runs inside the lobby-saturn-build image (see build.sh). No SGL, no Jo Engine.
# Output build/switchboard.bin is the image without its payload; mkdisc.py adds it.

SATURN_SDK_ROOT ?= /opt/saturn-sdk
CC      = $(SATURN_SDK_ROOT)/bin/sh-elf-gcc
OBJCOPY = $(SATURN_SDK_ROOT)/bin/sh-elf-objcopy
OBJDUMP = $(SATURN_SDK_ROOT)/bin/sh-elf-objdump
NM      = $(SATURN_SDK_ROOT)/bin/sh-elf-nm

# saturn-libs checkout, read-only; build.sh mounts it at /libs.
SATURN_LIBS ?= /libs
LIB_ROOT  = $(SATURN_LIBS)/saturn-io
BASE_ROOT = $(SATURN_LIBS)/saturn-base
BUILDDIR  = build
NAME      = switchboard

CFLAGS = -m2 -O2 -fomit-frame-pointer -ffreestanding \
	-Wall -Wextra -Wno-unused-parameter -fno-common \
	-I$(LIB_ROOT)/include -I$(BASE_ROOT)/include \
	-D__SATURN__ -DSATURN

LDFLAGS = -m2 -nostartfiles -T switchboard.ld -Wl,-Map,$(BUILDDIR)/$(NAME).map

OBJS = $(BUILDDIR)/crt0.o $(BUILDDIR)/main.o $(BUILDDIR)/nlc.o $(BUILDDIR)/sbc.o $(BUILDDIR)/sbframe.o \
       $(BUILDDIR)/xos_launch.o \
       $(BUILDDIR)/font_8x8.o $(BUILDDIR)/net.o

.PHONY: all clean
all: $(BUILDDIR)/$(NAME).bin $(BUILDDIR)/$(NAME).lst

$(BUILDDIR):
	mkdir -p $(BUILDDIR)

$(BUILDDIR)/crt0.o: crt0.S | $(BUILDDIR)
	$(CC) -m2 -c $< -o $@
$(BUILDDIR)/%.o: %.c xos_launch.h nlc.h sbc.h sbframe.h | $(BUILDDIR)
	$(CC) $(CFLAGS) -c $< -o $@
$(BUILDDIR)/net.o: $(LIB_ROOT)/src/net.c | $(BUILDDIR)
	$(CC) $(CFLAGS) -I$(LIB_ROOT)/src -c $< -o $@
$(BUILDDIR)/font_8x8.o: $(BASE_ROOT)/font_8x8.c | $(BUILDDIR)
	$(CC) $(CFLAGS) -c $< -o $@

$(BUILDDIR)/$(NAME).elf: $(OBJS) switchboard.ld
	$(CC) $(LDFLAGS) $(OBJS) -lc -lgcc -o $@

$(BUILDDIR)/$(NAME).lst: $(BUILDDIR)/$(NAME).elf
	$(OBJDUMP) -d $< > $@
	$(NM) -n $< | grep -E ' (start|___payload|__bss_start|__bss_end)$$'

$(BUILDDIR)/$(NAME).bin: $(BUILDDIR)/$(NAME).elf
	$(OBJCOPY) -O binary $< $@

clean:
	rm -rf $(BUILDDIR)
