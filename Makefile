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
VDP1_ROOT = $(SATURN_LIBS)/saturn-vdp1
BUILDDIR  = build
NAME      = switchboard
LOBBY_VERSION ?= dev
LT_COMMIT ?= unknown
# FRONT=aether: the switchboard in Aether's look (aether/README.md). Only build/switchboard.bin changes; the lobby and
# link test discs are the same. The default build's bytes do not change.
FRONT ?= switchboard

CFLAGS = -m2 -O2 -fomit-frame-pointer -ffreestanding -ffunction-sections -fdata-sections \
	-Wall -Wextra -Wno-unused-parameter -fno-common \
	-I$(LIB_ROOT)/include -I$(BASE_ROOT)/include -I$(VDP1_ROOT)/include -I. -Ipanel \
	-D__SATURN__ -DSATURN

LDFLAGS = -m2 -nostartfiles -T switchboard.ld -Wl,--gc-sections -Wl,-Map,$(BUILDDIR)/$(NAME).map

# The VDP1 text that draws the shared panel (lobby/screen.c): every screen of the switchboard and the lobby disc.
VDP1_OBJS = $(addprefix $(BUILDDIR)/vdp1/,saturn_vdp1_core.o saturn_vdp1_hw.o saturn_vdp1_text.o saturn_vdp1_regs.o \
       font.o font_builtin_8x8.o)

ifeq ($(FRONT),aether)
FRONT_CFLAGS = -DSB_FRONT_AETHER
F = $(BUILDDIR)/aether
FRONT_MAIN = $(F)/main.o
FRONT_SATCMD = $(F)/satcmd.o
FRONT_PANEL = $(F)/panel.o
FRONT_SCREEN = $(F)/screen.o $(F)/aether_mark.o
else ifeq ($(FRONT),switchboard)
FRONT_MAIN = $(BUILDDIR)/main.o
FRONT_SATCMD = $(BUILDDIR)/satcmd.o
FRONT_PANEL = $(BUILDDIR)/panel.o
FRONT_SCREEN = $(BUILDDIR)/lobby/screen.o
else
$(error FRONT is switchboard or aether)
endif

OBJS = $(BUILDDIR)/crt0.o $(FRONT_MAIN) $(BUILDDIR)/nlc.o $(BUILDDIR)/sbc.o $(BUILDDIR)/sbframe.o \
       $(BUILDDIR)/xos_launch.o $(BUILDDIR)/igrkeep.o $(BUILDDIR)/bupraw.o $(BUILDDIR)/smpcpad.o $(BUILDDIR)/satret.o $(FRONT_SATCMD) \
       $(BUILDDIR)/satlaunch.o $(BUILDDIR)/satboot.o $(BUILDDIR)/sbdte.o $(BUILDDIR)/net.o \
       $(FRONT_PANEL) $(FRONT_SCREEN) $(VDP1_OBJS)

# The lobby disc's program (lobby/): the helper call and the shared panel, drawn with saturn-vdp1 text.
LOBBY_OBJS = $(BUILDDIR)/crt0.o $(addprefix $(BUILDDIR)/lobby/,main.o screen.o) $(BUILDDIR)/panel.o $(BUILDDIR)/satret.o \
       $(BUILDDIR)/satcmd.o $(BUILDDIR)/smpcpad.o $(BUILDDIR)/nlc.o $(BUILDDIR)/sbc.o $(BUILDDIR)/sbframe.o $(BUILDDIR)/sbdte.o \
       $(BUILDDIR)/net.o $(VDP1_OBJS)

# The link test disc's program (linktest/): the helper call as a measured link, on VDP2 text.
LINKTEST_OBJS = $(BUILDDIR)/crt0.o $(addprefix $(BUILDDIR)/linktest/,main.o lt.o screen.o lab.o labclk.o labwire.o \
       labsd.o labprobe.o labseat.o) $(BUILDDIR)/satret.o \
       $(BUILDDIR)/satcmd.o $(BUILDDIR)/smpcpad.o $(BUILDDIR)/nlc.o $(BUILDDIR)/sbc.o $(BUILDDIR)/sbframe.o $(BUILDDIR)/sbdte.o \
       $(BUILDDIR)/net.o $(BUILDDIR)/font_8x8.o

.PHONY: all clean
all: $(BUILDDIR)/$(NAME).bin $(BUILDDIR)/$(NAME).lst $(BUILDDIR)/lobby.bin $(BUILDDIR)/linktest.bin

$(BUILDDIR):
	mkdir -p $(BUILDDIR)

$(BUILDDIR)/crt0.o: crt0.S | $(BUILDDIR)
	$(CC) -m2 -c $< -o $@
$(BUILDDIR)/%.o: %.c xos_launch.h igrkeep.h patches/common/igrdiag.h bupraw.h nlc.h sbc.h sbdte.h sbframe.h smpcpad.h satret.h satcmd.h satlaunch.h panel/panel.h lobby/screen.h | $(BUILDDIR)
	$(CC) $(CFLAGS) -DLOBBY_VERSION='"$(LOBBY_VERSION)"' -c $< -o $@
# satboot.o runs from low RAM alone (switchboard.ld .low): no calls out, so no library memset for its loops.
$(BUILDDIR)/satboot.o: satboot.c satlaunch.h | $(BUILDDIR)
	$(CC) $(CFLAGS) -fno-function-sections -fno-data-sections -fno-tree-loop-distribute-patterns -c $< -o $@
$(BUILDDIR)/panel.o: panel/panel.c panel/panel.h sbc.h | $(BUILDDIR)
	$(CC) $(CFLAGS) -c $< -o $@
# FRONT=aether: its own main, panel and satcmd objects (SB_FRONT_AETHER), and aether/
AETHER_HDRS = aether/screen.h aether/aether_mark.h panel/panel.h sbc.h
$(BUILDDIR)/aether/main.o: main.c xos_launch.h igrkeep.h patches/common/igrdiag.h bupraw.h nlc.h sbc.h sbdte.h sbframe.h smpcpad.h satret.h satcmd.h satlaunch.h $(AETHER_HDRS) | $(BUILDDIR)
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) $(FRONT_CFLAGS) -DLOBBY_VERSION='"$(LOBBY_VERSION)"' -c $< -o $@
$(BUILDDIR)/aether/panel.o: panel/panel.c panel/panel.h sbc.h | $(BUILDDIR)
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) $(FRONT_CFLAGS) -c $< -o $@
$(BUILDDIR)/aether/satcmd.o: satcmd.c satcmd.h aether/screen.h | $(BUILDDIR)
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) $(FRONT_CFLAGS) -c $< -o $@
$(BUILDDIR)/aether/%.o: aether/%.c $(AETHER_HDRS) | $(BUILDDIR)
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) $(FRONT_CFLAGS) -c $< -o $@
$(BUILDDIR)/lobby/%.o: lobby/%.c lobby/screen.h panel/panel.h sbc.h sbdte.h nlc.h smpcpad.h | $(BUILDDIR)
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -DLOBBY_VERSION='"$(LOBBY_VERSION)"' -c $< -o $@
LT_HDRS = $(wildcard linktest/*.h) sbc.h sbdte.h sbframe.h nlc.h smpcpad.h satret.h satcmd.h patches/common/lsnet.h
# Lab mode at the hooks' own flags (patches/common/hook.mk): labseat.c times lsnet.h as they build it.
$(BUILDDIR)/linktest/lab%.o: linktest/lab%.c $(LT_HDRS) | $(BUILDDIR)
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) $(LT_CFLAGS) -Os -fno-tree-loop-distribute-patterns -DLOBBY_VERSION='"$(LOBBY_VERSION)"' \
	    -DLT_COMMIT='"$(LT_COMMIT)"' -c $< -o $@
$(BUILDDIR)/linktest/%.o: linktest/%.c $(LT_HDRS) | $(BUILDDIR)
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) $(LT_CFLAGS) -DLOBBY_VERSION='"$(LOBBY_VERSION)"' -DLT_COMMIT='"$(LT_COMMIT)"' -c $< -o $@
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

$(BUILDDIR)/$(NAME).elf: $(OBJS) switchboard.ld
	$(CC) $(LDFLAGS) $(OBJS) -lc -lgcc -o $@

$(BUILDDIR)/lobby.elf: $(LOBBY_OBJS) lobby/lobby.ld
	$(CC) -m2 -nostartfiles -T lobby/lobby.ld -Wl,--gc-sections -Wl,-Map,$(BUILDDIR)/lobby.map $(LOBBY_OBJS) -lc -lgcc -o $@

$(BUILDDIR)/linktest.elf: $(LINKTEST_OBJS) lobby/lobby.ld
	$(CC) -m2 -nostartfiles -T lobby/lobby.ld -Wl,--gc-sections -Wl,-Map,$(BUILDDIR)/linktest.map $(LINKTEST_OBJS) -lc -lgcc -o $@

# The lab interface's budget (notes/lab-interface.md section 7): RAM ends below 0x06070000, far under the stack.
$(BUILDDIR)/linktest.bin: $(BUILDDIR)/linktest.elf
	$(OBJCOPY) -O binary $< $@
	$(NM) -n $< | grep -E ' (start|__bss_start|__bss_end)$$'
	@end=$$($(NM) $< | awk '$$3 == "__bss_end" { print $$1 }'); \
	  if [ $$((0x$$end)) -gt $$((0x06070000)) ]; then echo "linktest: RAM ends at 0x$$end, past 0x06070000" >&2; exit 1; fi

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
