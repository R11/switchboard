/* Appended to XBAND/H2HLIBUS.BIN, which the switchboard loads at 0x06002F00 (ends 0x06005192). .bss follows the
   code, below the switchboard's seed (0x06005FFC) and 0KRNL.BIN (0x06006000), in RAM the game never writes. */
ENTRY(_hook_getper)
SECTIONS
{
    . = 0x06005194;
    .text : { *(.text.hook_getper) *(.text*) *(.rodata*) }
    .data : { *(.data*) }
    _hook_file_end = .;
    . = ALIGN(4);
    .bss (NOLOAD) : { *(.bss*) *(COMMON) }
    _hook_bss_end = .;
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
ASSERT(_hook_bss_end <= 0x06005FF8, "hook state overlaps the seed")
