/* In GHIP.BIN's tail: copied with the IP's 0x2000 bytes to 0x06002000; the game never writes past 0x06003300. */
ENTRY(_hook_getper)
SECTIONS
{
    . = 0x06003400;
    .text : { *(.text.hook_getper) *(.text*) *(.rodata*) }
    .data : { *(.data*) }
    .bss : { *(.bss*) *(COMMON) }
    _hook_end = .;
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
