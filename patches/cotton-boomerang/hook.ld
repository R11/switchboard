/* Appended to A00.BIN (loaded at 0x06004000, its bss ends 0x0604F74C): the hook, its bss and the shared save stay in
   0x0604F750-0x06059FFF, below the overlays' base, which nothing in the game addresses. */
ENTRY(_hook_boot)
SECTIONS
{
    . = 0x0604F750;
    _hook_start = .;
    .text : { *(.text*) *(.rodata*) }
    .data : { *(.data*) }
    _hook_end = .;
    .bss ALIGN(4) (NOLOAD) : { _bss_start = .; *(.bss.S) *(.bss*) *(COMMON) . = ALIGN(4); _bss_end = .; }
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
_hook_max = 0x06058000;
_bss_max = 0x06059000;          /* the shared save (hook.c LS_SAVE_AT, mkcb.py SAVE_ADDR) */
ASSERT(_hook_end <= _hook_max, "hook code runs into its bss window")
ASSERT(_bss_end <= _bss_max, "hook bss runs into the shared save")
