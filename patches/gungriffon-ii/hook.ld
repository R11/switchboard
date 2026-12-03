/* In G5's glue (/GAME2/0 file 0x4000-0x7FFF, copied by its stub to 0x002EC000): the hook replaces G5's modem transport
   code, 0x002EC400-0x002EE1FF, which nothing calls once mkg5.py repoints the game layer's pool words; the stub copies
   the region every boot and mkg5.py zero-fills after hook.bin, so the bss ships as zeros. */
SECTIONS
{
    . = 0x002EC400;
    _hook_start = .;
    .text : { *(.text*) *(.rodata*) }
    .data : { *(.data*) }
    .bss : { *(.bss*) *(COMMON) }
    _hook_end = .;
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
_hook_max = 0x002EE200;         /* G5's game layer */
ASSERT(_hook_end <= _hook_max, "hook past G5's transport code (0x002EC400-0x002EE1FF)")
