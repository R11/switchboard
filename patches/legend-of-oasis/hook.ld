/* In OASIP.BIN's tail: the retail IP's zero 0x06003000-0x06003FF7 (the switchboard copies the file to 0x06002000);
   the mailbox is the last 8 bytes. The session's save (0x2E4 bytes) and the bss are in the IP's security code, dead
   once hook_boot runs, below Aether's in-game-reset stub at 0x06002800. */
ENTRY(_hook_boot)
SECTIONS
{
    . = 0x06003000;
    _hook_start = .;
    .text : { *(.text.*) *(.text) *(.rodata*) }
    .data : { *(.data*) }
    _hook_end = .;
    .text2 0x06002500 : { _text2 = .; *(.text2*) _text2_end = .; }
    .bss 0x060023E8 (NOLOAD) : { _bss_start = .; *(.bss*) *(COMMON) . = ALIGN(4); _bss_end = .; }
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
_hook_max = 0x06003FF8;         /* the mailbox; 0TH2.BIN at 0x06004000 */
ASSERT(_hook_end <= _hook_max, "hook runs into the mailbox")
_text2_max = 0x06002800;        /* Aether's in-game-reset stub (igrkeep.h) */
ASSERT(_text2_end <= _text2_max, "hook .text2 runs into Aether's stub")
ASSERT(_text2_end - _text2 <= 1024, "hook .text2 past 0TH2.BIN's last sector")
_bss_max = 0x06002500;          /* .text2 */
ASSERT(_bss_end <= _bss_max, "hook state runs into Aether's stub")
