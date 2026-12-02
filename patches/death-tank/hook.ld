/* In TANKIP.BIN's tail: copied with the IP's 0x2000 bytes to 0x06002000; the IP's code ends at 0x06002E2B and the
   game loads at 0x06004000. The mailbox is the last 8 bytes. bss is in the IP's security code, dead once hook_boot runs;
   rig/lsharness.py's mailbox is at 0x06002800. */
ENTRY(_hook_wait)
SECTIONS
{
    . = 0x06002E40;
    _hook_start = .;
    .text : { *(.text.hook_wait) *(.text*) *(.rodata*) }
    .data : { *(.data*) }
    _hook_end = .;
    .bss 0x06002200 (NOLOAD) : { _bss_start = .; *(.bss.S) *(.bss*) *(COMMON) . = ALIGN(4); _bss_end = .; }
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
_hook_max = 0x06003FF8;         /* the mailbox */
_bss_max = 0x06002800;          /* rig/lsharness.py's mailbox */
ASSERT(_hook_end <= _hook_max, "hook code runs into the mailbox")
ASSERT(_bss_end <= _bss_max, "hook bss runs into the rig's mailbox")
