/* In DDIP.BIN's tail: copied with the IP's 0x2000 bytes to 0x06002000. The IP's own boot code keeps work RAM at
   0x06003270-0x060032E7, so the hook starts at 0x06003300; the mailbox is the last 8 bytes. bss and the shared save are
   in the IP's security code, dead once hook_boot runs, below 0x06002500 (01AAAAAA.BIN's main writes that word). */
ENTRY(_hook_boot)
SECTIONS
{
    . = 0x06003300;
    _hook_start = .;
    .text : { *(.text*) *(.rodata*) }
    .data : { *(.data*) }
    _hook_end = .;
    .bss 0x06002100 (NOLOAD) : { _bss_start = .; *(.bss.S) *(.bss*) *(COMMON) . = ALIGN(4); _bss_end = .; }
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
_hook_max = 0x06003FF8;         /* the mailbox */
_bss_max = 0x06002300;          /* the shared save (mkddp.py SAVE_ADDR) */
ASSERT(_hook_end <= _hook_max, "hook code runs into the mailbox")
ASSERT(_bss_end <= _bss_max, "hook bss runs into the shared save")
