/* Appended to XBAND/H2HLIBUS.BIN, which the switchboard loads at 0x06002F00 (ends 0x06005192), up to the switchboard's
   seeds (0x06005FF8) and 0KRNL.BIN (0x06006000). bss is in the IP's security code, dead once 0KRNL.BIN runs, below
   Aether's in-game-reset stub (0x06002800); the session's save is in the IP's tail (0x06002EB0). */
ENTRY(_hook_getper)
SECTIONS
{
    . = 0x06005194;
    _hook_start = .;
    .text : { *(.text.hook_getper) *(.text*) *(.rodata*) }
    .data : { *(.data*) }
    _hook_end = .;
    .bss 0x06002300 (NOLOAD) : { _bss_start = .; *(.bss.S) *(.bss*) *(COMMON) . = ALIGN(4); _bss_end = .; }
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
_hook_max = 0x06005FF8;         /* the switchboard's seeds; mkbomb.py's LIB_END */
_bss_max = 0x06002800;          /* Aether's in-game-reset stub (igrkeep.h) */
ASSERT(_hook_end <= _hook_max, "hook code runs into the seeds")
ASSERT(_bss_end <= _bss_max, "hook state runs into Aether's stub")
