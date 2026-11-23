/* In FMIP.BIN's tail: copied with the IP's 0x2000 bytes to 0x06002000; the IP's code ends at 0x06002E2B and the
   game loads at 0x06004000. The mailbox is the last 8 bytes. */
ENTRY(_hook_pad)
SECTIONS
{
    . = 0x06002E40;
    .text : { *(.text.hook_pad) *(.text*) *(.rodata*) }
    .data : { *(.data*) }
    .bss : { *(.bss*) *(COMMON) }
    _hook_end = .;
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
