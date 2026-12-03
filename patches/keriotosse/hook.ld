/* In /KERI/0's glue segment: the K10a stub copies it to 0x060F6000, 0x5790 bytes, bss included (mkker4.py pads the
   image with zeros to _hook_end); the stub zeroes from 0x060FB790 after its copies, so nothing may lie past it. */
SECTIONS
{
    . = 0x060F6000;
    _hook_start = .;
    .text : { *(.text*) *(.rodata*) }
    .data : { *(.data*) }
    .bss : { *(.bss*) *(COMMON) }
    _hook_end = .;
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
_hook_max = 0x060FB790;         /* the stub's zero pass */
ASSERT(_hook_end <= _hook_max, "hook past the K10a glue segment (0x060F6000-0x060FB790)")
