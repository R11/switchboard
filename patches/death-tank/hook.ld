/* In TANKIP.BIN's tail: copied with the IP's 0x2000 bytes to 0x06002000; the IP's code ends at 0x06002E2B and the
   game loads at 0x06004000. The mailbox is the last 8 bytes. bss is in the IP's security code, dead once hook_boot runs;
   rig/lsharness.py's mailbox is at 0x06002800. */
ENTRY(_hook_wait)
SECTIONS
{
    . = 0x06002E40;
    .text : { *(.text.hook_wait) *(.text*) *(.rodata*) }
    .data : { *(.data*) }
    _hook_end = .;
    .bss 0x06002200 (NOLOAD) : { _bss_start = .; *(.bss.S) *(.bss*) *(COMMON) _bss_end = .; }
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
