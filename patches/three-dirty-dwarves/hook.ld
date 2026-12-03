/* In val12's heap carve: the /RALLY/0 stub copies 0x3868 bytes of the file (mk3dd.py pads the image with zeros to
   _hook_end) to 0x060FC100 and zeroes 0x060FF968-0x06100000; the mailbox sits just below, 0x060FC0F8. */
SECTIONS
{
    . = 0x060FC100;
    _hook_start = .;
    .text : { *(.text*) *(.rodata*) }
    .data : { *(.data*) }
    .bss : { *(.bss*) *(COMMON) }
    _hook_end = .;
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
_hook_max = 0x060FF968;         /* the stub's zero pass */
ASSERT(_hook_end <= _hook_max, "hook past val12's lib + halter file area (0x060FC100 + 0x3868)")
