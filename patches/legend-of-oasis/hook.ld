/* In OASIP.BIN's tail: the retail IP's zero 0x06003000-0x06003FF7 (the switchboard copies the file to 0x06002000);
   the mailbox is the last 8 bytes. The session's save (0x2E4 bytes) and the bss are in the IP's security code, dead
   once hook_boot runs, below Aether's in-game-reset stub at 0x06002800. */
ENTRY(_hook_boot)
SECTIONS
{
    . = 0x06003000;
    _hook_start = .;
    .text : { *(.text*) *(.rodata*) }
    .data : { *(.data*) }
    _hook_end = .;
    .bss 0x060023E8 (NOLOAD) : { _bss_start = .; *(.bss*) *(COMMON) . = ALIGN(4); _bss_end = .; }
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
_hook_max = 0x06003FF8;         /* the mailbox; 0TH2.BIN at 0x06004000 */
ASSERT(_hook_end <= _hook_max, "hook runs into the mailbox")
_bss_max = 0x06002800;          /* Aether's in-game-reset stub (igrkeep.h) */
ASSERT(_bss_end <= _bss_max, "hook state runs into Aether's stub")
