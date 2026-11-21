/* In the IP's unused tail: the BIOS loads the IP's 0x2000 bytes at 0x06002000; the game never writes past 0x06003300. */
ENTRY(_hook_getper)
SECTIONS
{
    . = 0x06003400;
    .text : { *(.text.hook_getper) *(.text*) *(.rodata*) }
    .data : { *(.data*) }
    .bss : { *(.bss*) *(COMMON) }
    _hook_end = .;
    . = 0x06003800;
    .sched (NOLOAD) : { *(.sched) }
    _sched_end = .;
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
