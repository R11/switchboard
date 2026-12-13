/* .text/.data/.bss at 0x060F6000-0x060FB790 (hook_boot copies it from /KERI/0's tail); .text2 (hook_boot) in
   KERIIP.BIN's tail 0x06003388-0x06004000. See NOTES.md. */
ENTRY(_hook_boot)
SECTIONS
{
    . = 0x060F6000;
    _hook_start = .;
    .text : { *(.text) *(.text.*) *(.rodata*) }
    .data : { *(.data*) }
    . = ALIGN(4);
    _image_end = .;
    .bss : { *(.bss*) *(COMMON) }
    . = ALIGN(4);
    _hook_end = .;
    .text2 0x06003400 : { _text2 = .; *(.text2*) _text2_end = .; }
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
_hook_max = 0x060FB790;         /* K10a's glue end (its stub zeroed from here) */
_text2_max = 0x06004000;        /* the kernel */
ASSERT(_hook_end <= _hook_max, "hook past 0x060FB790")
ASSERT(_text2_end <= _text2_max, "hook .text2 runs into the kernel at 0x06004000")
ASSERT(_text2 >= 0x06003388, "hook .text2 on the shared save")
