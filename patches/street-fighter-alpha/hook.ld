/* Appended to 1STREAD.PRG (loaded at 0x06008000, 321,499 bytes): the hook, its bss and the shared save stay in
   0x060567E0-0x06057FFF, below GMAIN.Z's base, which nothing in the game addresses. */
ENTRY(_hook_boot)
SECTIONS
{
    . = 0x060567E0;
    _hook_start = .;
    .text : { *(.text*) *(.rodata*) }
    .data : { *(.data*) }
    _hook_end = .;
    .bss ALIGN(4) (NOLOAD) : { _bss_start = .; *(.bss.S) *(.bss*) *(COMMON) . = ALIGN(4); _bss_end = .; }
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
_hook_max = 0x06057500;
_bss_max = 0x06057600;          /* the rig's mailbox (HARNESS), then the shared save at 0x06057800 (hook.c LS_SAVE_AT) */
ASSERT(_hook_end <= _hook_max, "hook code runs into its bss window")
ASSERT(_bss_end <= _bss_max, "hook bss runs into the rig's mailbox and the shared save")
