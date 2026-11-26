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
APP_ROOT  = $(SATURN_LIBS)/saturn-app
VDP2_ROOT = $(SATURN_LIBS)/saturn-vdp2
VDP1_ROOT = $(SATURN_LIBS)/saturn-vdp1
BUILDDIR  = build
NAME      = switchboard
LOBBY_VERSION ?= dev

CFLAGS = -m2 -O2 -fomit-frame-pointer -ffreestanding -ffunction-sections -fdata-sections \
	-Wall -Wextra -Wno-unused-parameter -fno-common \
	-I$(LIB_ROOT)/include -I$(BASE_ROOT)/include -I$(APP_ROOT)/include -I$(VDP2_ROOT)/include -I$(VDP1_ROOT)/include -I. -Ipanel \
	-D__SATURN__ -DSATURN

LDFLAGS = -m2 -nostartfiles -T switchboard.ld -Wl,--gc-sections -Wl,-Map,$(BUILDDIR)/$(NAME).map

# The VDP1 text that draws the shared panel (the lobby disc's screen, lobby/screen.c).
VDP1_OBJS = $(addprefix $(BUILDDIR)/vdp1/,saturn_vdp1_core.o saturn_vdp1_hw.o saturn_vdp1_text.o saturn_vdp1_regs.o \
       font.o font_builtin_8x8.o)

OBJS = $(BUILDDIR)/crt0.o $(BUILDDIR)/main.o $(BUILDDIR)/nlc.o $(BUILDDIR)/sbc.o $(BUILDDIR)/sbframe.o \
       $(BUILDDIR)/xos_launch.o $(BUILDDIR)/bupraw.o $(BUILDDIR)/ui.o $(BUILDDIR)/smpcpad.o $(BUILDDIR)/satret.o \
       $(BUILDDIR)/satlaunch.o $(BUILDDIR)/satboot.o \
       $(BUILDDIR)/font_8x8.o $(BUILDDIR)/net.o \
       $(BUILDDIR)/saturn_app_core.o $(BUILDDIR)/keyboard.o $(BUILDDIR)/saturn_vdp2_core.o \
       $(BUILDDIR)/panel.o $(BUILDDIR)/lobby/screen.o $(VDP1_OBJS)

# The lobby disc's program (lobby/): the helper call and the shared panel, drawn with saturn-vdp1 text.
LOBBY_OBJS = $(BUILDDIR)/crt0.o $(addprefix $(BUILDDIR)/lobby/,main.o screen.o) $(BUILDDIR)/panel.o $(BUILDDIR)/satret.o \
       $(BUILDDIR)/smpcpad.o $(BUILDDIR)/nlc.o $(BUILDDIR)/sbc.o $(BUILDDIR)/sbframe.o $(BUILDDIR)/net.o $(VDP1_OBJS)

# The link test disc's program (linktest/): the helper call as a measured link, on VDP2 text.
LINKTEST_OBJS = $(BUILDDIR)/crt0.o $(addprefix $(BUILDDIR)/linktest/,main.o lt.o screen.o) $(BUILDDIR)/satret.o \
       $(BUILDDIR)/smpcpad.o $(BUILDDIR)/nlc.o $(BUILDDIR)/sbc.o $(BUILDDIR)/sbframe.o $(BUILDDIR)/net.o \
       $(BUILDDIR)/font_8x8.o

.PHONY: all clean
all: $(BUILDDIR)/$(NAME).bin $(BUILDDIR)/$(NAME).lst $(BUILDDIR)/lobby.bin $(BUILDDIR)/linktest.bin

$(BUILDDIR):
	mkdir -p $(BUILDDIR)

$(BUILDDIR)/crt0.o: crt0.S | $(BUILDDIR)
	$(CC) -m2 -c $< -o $@
$(BUILDDIR)/%.o: %.c xos_launch.h bupraw.h nlc.h sbc.h sbframe.h ui.h smpcpad.h satret.h satlaunch.h panel/panel.h lobby/screen.h | $(BUILDDIR)
	$(CC) $(CFLAGS) -DLOBBY_VERSION='"$(LOBBY_VERSION)"' -c $< -o $@
# satboot.o runs from low RAM alone (switchboard.ld .low): no calls out, so no library memset for its loops.
$(BUILDDIR)/satboot.o: satboot.c satlaunch.h | $(BUILDDIR)
	$(CC) $(CFLAGS) -fno-function-sections -fno-data-sections -fno-tree-loop-distribute-patterns -c $< -o $@
$(BUILDDIR)/panel.o: panel/panel.c panel/panel.h sbc.h | $(BUILDDIR)
	$(CC) $(CFLAGS) -c $< -o $@
$(BUILDDIR)/lobby/%.o: lobby/%.c lobby/screen.h panel/panel.h sbc.h nlc.h smpcpad.h | $(BUILDDIR)
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -DLOBBY_VERSION='"$(LOBBY_VERSION)"' -c $< -o $@
$(BUILDDIR)/linktest/%.o: linktest/%.c linktest/lt.h linktest/screen.h sbc.h sbframe.h nlc.h smpcpad.h satret.h | $(BUILDDIR)
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -DLOBBY_VERSION='"$(LOBBY_VERSION)"' -c $< -o $@
$(BUILDDIR)/vdp1/%.o: $(VDP1_ROOT)/core/%.c | $(BUILDDIR)
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -c $< -o $@
$(BUILDDIR)/vdp1/%.o: $(VDP1_ROOT)/saturn/%.c | $(BUILDDIR)
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -c $< -o $@
$(BUILDDIR)/vdp1/%.o: $(BASE_ROOT)/%.c | $(BUILDDIR)
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -c $< -o $@
$(BUILDDIR)/vdp1/%.o: $(BASE_ROOT)/fonts/%.c | $(BUILDDIR)
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -c $< -o $@
$(BUILDDIR)/net.o: $(LIB_ROOT)/src/net.c | $(BUILDDIR)
	$(CC) $(CFLAGS) -I$(LIB_ROOT)/src -c $< -o $@
$(BUILDDIR)/font_8x8.o: $(BASE_ROOT)/font_8x8.c | $(BUILDDIR)
	$(CC) $(CFLAGS) -c $< -o $@
# saturn-app: only the scene helpers (core) and the keyboard widget survive --gc-sections.
$(BUILDDIR)/saturn_app_core.o: $(APP_ROOT)/core/saturn_app_core.c | $(BUILDDIR)
	$(CC) $(CFLAGS) -c $< -o $@
$(BUILDDIR)/keyboard.o: $(APP_ROOT)/widgets/keyboard.c | $(BUILDDIR)
	$(CC) $(CFLAGS) -c $< -o $@
$(BUILDDIR)/saturn_vdp2_core.o: $(VDP2_ROOT)/core/saturn_vdp2_core.c | $(BUILDDIR)
	$(CC) $(CFLAGS) -c $< -o $@

$(BUILDDIR)/$(NAME).elf: $(OBJS) switchboard.ld
	$(CC) $(LDFLAGS) $(OBJS) -lc -lgcc -o $@

$(BUILDDIR)/lobby.elf: $(LOBBY_OBJS) lobby/lobby.ld
	$(CC) -m2 -nostartfiles -T lobby/lobby.ld -Wl,--gc-sections -Wl,-Map,$(BUILDDIR)/lobby.map $(LOBBY_OBJS) -lc -lgcc -o $@

$(BUILDDIR)/linktest.elf: $(LINKTEST_OBJS) lobby/lobby.ld
	$(CC) -m2 -nostartfiles -T lobby/lobby.ld -Wl,--gc-sections -Wl,-Map,$(BUILDDIR)/linktest.map $(LINKTEST_OBJS) -lc -lgcc -o $@

$(BUILDDIR)/linktest.bin: $(BUILDDIR)/linktest.elf
	$(OBJCOPY) -O binary $< $@
	$(NM) -n $< | grep -E ' (start|__bss_start|__bss_end)$$'

$(BUILDDIR)/lobby.bin: $(BUILDDIR)/lobby.elf
	$(OBJCOPY) -O binary $< $@
	$(NM) -n $< | grep -E ' (start|__bss_start|__bss_end)$$'

$(BUILDDIR)/$(NAME).lst: $(BUILDDIR)/$(NAME).elf
	$(OBJDUMP) -d $< > $@
	$(NM) -n $< | grep -E ' (start|___payload|__bss_start|__bss_end)$$'

$(BUILDDIR)/$(NAME).bin: $(BUILDDIR)/$(NAME).elf
	$(OBJCOPY) -O binary $< $@

clean:
	rm -rf $(BUILDDIR)
