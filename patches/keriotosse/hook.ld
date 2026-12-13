/* .text/.data: appended to /KERI/0 after the retail kernel (0x060170E8 once loaded); hook_boot copies it to 0x060F6000
   and zeroes from _image_end (bss included) to 0x06100000, so nothing may lie past 0x060FB790 (the user's ledgered
   window ends at SGL's TransList 0x060FB800). .text2: hook_boot alone, in KERIIP.BIN's zero tail (the IP's code ends at
   0x060032AB, its RAM words 0x060032B0/2, the shared save 0x06003300-0x06003387), before the kernel at 0x06004000.
   0x06002800-0x06002D47 is Aether's in-game-reset stub: nothing here. */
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
