/* In GHIP.BIN's tail: copied with the IP's 0x2000 bytes to 0x06002000; the IP's own code clears 0x060032BC-0x0600331B
   before its jsr to the hook. The mailbox is the last 8 bytes. The session's save (0x4B4 bytes) and the bss are in the
   IP's security code, dead once hook_boot runs. */
ENTRY(_hook_getper)
SECTIONS
{
    . = 0x06003320;
    _hook_start = .;
    .text : { *(.text.hook_getper) *(.text.*) *(.text) *(.rodata*) }
    .data : { *(.data*) }
    _hook_end = .;
    .text2 0x06002E00 : { _text2 = .; *(.text2*) _text2_end = .; }
    .bss 0x060025B8 (NOLOAD) : { _bss_start = .; *(.bss.S) *(.bss*) *(COMMON) . = ALIGN(4); _bss_end = .; }
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
_hook_max = 0x06003FF8;         /* the mailbox; 0KRNL.BIN at 0x06004000 */
ASSERT(_hook_end <= _hook_max, "hook runs into the mailbox")
_text2_max = 0x060032AC;        /* the AIP's code, dead after its jsr; its data follows */
ASSERT(_text2_end <= _text2_max, "hook .text2 runs into the AIP's data")
ASSERT(_text2_end - _text2 <= 760, "hook .text2 past BUP_CHK.BIN's last sector")
_bss_max = 0x06002800;          /* Aether's in-game-reset stub (igrkeep.h); rig/lsharness.py's mailbox */
ASSERT(_bss_end <= _bss_max, "hook state runs into Aether's stub")
