/* In GHIP.BIN's tail: copied with the IP's 0x2000 bytes to 0x06002000; the game never writes past 0x06003300. The
   bss ships as the tail's zeros; G goes below the mailbox, in zeros mkgh.py checks. */
ENTRY(_hook_getper)
SECTIONS
{
    .tail 0x06003300 (NOLOAD) : { _tail = .; *(.bss.G) _tail_end = .; }
    . = 0x06003400;
    _hook_start = .;
    .text : { *(.text.hook_getper) *(.text*) *(.rodata*) }
    .data : { *(.data*) }
    .bss : { *(.bss.S) *(.bss*) *(COMMON) }
    _hook_end = .;
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
_hook_max = 0x06004000;         /* 0KRNL.BIN */
ASSERT(_hook_end <= _hook_max, "hook runs into 0KRNL.BIN")
_tail_max = 0x060033F8;         /* the mailbox */
ASSERT(_tail_end <= _tail_max, "hook state runs into the mailbox")
