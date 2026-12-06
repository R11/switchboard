/* Appended to XBAND/H2HLIBUS.BIN, which the switchboard loads at 0x06002F00 (ends 0x06005192). .bss follows the
   code, below the switchboard's seed (0x06005FFC) and 0KRNL.BIN (0x06006000), in RAM the game never writes. */
ENTRY(_hook_getper)
SECTIONS
{
    . = 0x06005194;
    _hook_start = .;
    .text : { *(.text.hook_getper) *(.text*) *(.rodata*) }
    .data : { *(.data*) }
    _hook_end = .;
    . = ALIGN(4);
    .bss (NOLOAD) : { _bss_start = .; *(.bss.S) *(.bss*) *(COMMON) . = ALIGN(4); _bss_end = .; }
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
_hook_max = 0x06005E34;         /* mkbomb.py's LIB_END: the most the bss below the seed leaves */
_bss_max = 0x06005FF8;          /* the switchboard's seed */
ASSERT(_hook_end <= _hook_max, "hook code past H2HLIBUS.BIN's extent")
ASSERT(_bss_end <= _bss_max, "hook state overlaps the seed")
