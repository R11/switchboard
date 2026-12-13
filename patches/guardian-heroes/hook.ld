/* In GHIP.BIN's tail: copied with the IP's 0x2000 bytes to 0x06002000; the game never writes past 0x06003300. The
   mailbox is the last 8 bytes. The session's save (hook.c LS_SAVE_AT, 0x4B4 bytes) and the bss are in the IP's security
   code, dead once hook_boot runs, which zeroes the bss. */
ENTRY(_hook_getper)
SECTIONS
{
    . = 0x06003300;
    _hook_start = .;
    .text : { *(.text.hook_getper) *(.text*) *(.rodata*) }
    .data : { *(.data*) }
    _hook_end = .;
    .bss 0x060025B8 (NOLOAD) : { _bss_start = .; *(.bss.S) *(.bss*) *(COMMON) . = ALIGN(4); _bss_end = .; }
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
_hook_max = 0x06003FF8;         /* the mailbox; 0KRNL.BIN at 0x06004000 */
ASSERT(_hook_end <= _hook_max, "hook runs into the mailbox")
_bss_max = 0x06002800;          /* Aether's in-game-reset stub (igrkeep.h); rig/lsharness.py's mailbox */
ASSERT(_bss_end <= _bss_max, "hook state runs into Aether's stub")
