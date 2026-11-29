/* In NBAIP.BIN's tail: copied with the IP's 0x2000 bytes to 0x06002000; the IP's code ends at 0x06002F0C and the
   game loads at 0x06010000. The mailbox is the last 8 bytes. bss is in the IP's security code, dead once hook_boot
   runs; rig/lsharness.py's mailbox is at 0x06002800. */
ENTRY(_hook_latch)
SECTIONS
{
    . = 0x06002F10;
    .text : { *(.text.hook_latch) *(.text*) *(.rodata*) }
    .data : { *(.data*) }
    _hook_end = .;
    .bss 0x06002200 (NOLOAD) : { _bss_start = .; *(.bss.S) *(.bss*) *(COMMON) _bss_end = .; }
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
