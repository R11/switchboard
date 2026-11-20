/* Appended to XBAND/H2HLIBUS.BIN, which the boot loads at 0x06002F00 (ends 0x06005192). */
ENTRY(_hook_getper)
SECTIONS
{
    . = 0x060051A0;
    .text : { *(.text.hook_getper) *(.text*) *(.rodata*) }
    .data : { *(.data*) }
    .bss : { *(.bss*) *(COMMON) }
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
