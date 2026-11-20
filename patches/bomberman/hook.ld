/* Appended to XBAND/H2HLIBUS.BIN, which the boot loads at 0x06002F00 (ends 0x06005192); the file's extent ends at
   0x06005700. .bss sits past it, below 0KRNL.BIN (0x06006000), in RAM the game never writes. */
ENTRY(_hook_getper)
SECTIONS
{
    . = 0x060051A0;
    .text : { *(.text.hook_getper) *(.text*) *(.rodata*) }
    .data : { *(.data*) }
    _hook_file_end = .;
    . = 0x06005700;
    .bss (NOLOAD) : { *(.bss*) *(COMMON) }
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
