/* In FPSIP.BIN's tail: copied with the IP's 0x2000 bytes to 0x06002000; the IP's code ends at 0x06002E2F (its jmp
   literal 0x06002E28) and 1ST.BIN loads at 0x06004000. The mailbox is the last 8 bytes. bss is in 1ST.BIN's match
   monitor 0x06016398-0x06016E7F (no reference to it in 1ST/2ND/3RD; canary clean), zeroed by hook_boot. */
ENTRY(_hook_boot)
SECTIONS
{
    . = 0x06002E40;
    _hook_start = .;
    .text : { *(.text.hook_boot) *(.text*) *(.rodata*) }
    .data : { *(.data*) }
    _hook_end = .;
    .bss 0x06016398 (NOLOAD) : { _bss_start = .; *(.bss*) *(COMMON) . = ALIGN(4); _bss_end = .; }
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
_hook_max = 0x06003FF8;         /* the mailbox */
_bss_max = 0x06016E80;          /* the monitor's strings, read by its debug setup */
ASSERT(_hook_end <= _hook_max, "hook code runs into the mailbox")
ASSERT(_bss_end <= _bss_max, "hook bss runs past the match monitor")
