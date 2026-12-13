/* In GFIP.BIN's tail: loaded with the IP's 0x2000 bytes to 0x06002000. The IP's own boot code keeps work RAM to
   0x060032AB, so the hook starts at 0x060032C0; the mailbox is the last 8 bytes. bss and the shared save are in the IP's
   security code, dead once hook_boot runs, below Aether's stub at 0x06002800. */
ENTRY(_hook_boot)
SECTIONS
{
    . = 0x060032C0;
    _hook_start = .;
    .text : { *(.text*) *(.rodata*) }
    .data : { *(.data*) }
    _hook_end = .;
    .bss 0x06002100 (NOLOAD) : { _bss_start = .; *(.bss.S) *(.bss*) *(COMMON) . = ALIGN(4); _bss_end = .; }
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
_hook_max = 0x06003FF8;         /* the mailbox */
_bss_max = 0x060025FC;          /* the shared save (mkgf.py SAVE_ADDR) */
ASSERT(_hook_end <= _hook_max, "hook code runs into the mailbox")
ASSERT(_bss_end <= _bss_max, "hook bss runs into the shared save")
