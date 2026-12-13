/* In FVIP.BIN's tail: copied with the IP's 0x2000 bytes to 0x06002000; the IP's code ends at 0x06002E2B and the
   game loads at 0x06004000. The mailbox is the last 8 bytes. bss is in the IP's security code, dead once hook_boot runs,
   after the fake pad records (hook.c FAKE_PER: 0x06002100 and 0x06002268) and below Aether's stub (0x06002800). */
ENTRY(_hook_pad)
SECTIONS
{
    . = 0x06002E40;
    _hook_start = .;
    .text : { *(.text.hook_pad) *(.text*) *(.rodata*) }
    .data : { *(.data*) }
    _hook_end = .;
    .bss 0x06002270 (NOLOAD) : { _bss_start = .; *(.bss.S) *(.bss*) *(COMMON) . = ALIGN(4); _bss_end = .; }
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
_hook_max = 0x06003FF8;         /* the mailbox */
_bss_max = 0x06002800;          /* Aether's stub; rig/lsharness.py's mailbox */
ASSERT(_hook_end <= _hook_max, "hook code runs into the mailbox")
ASSERT(_bss_end <= _bss_max, "hook bss runs into Aether's stub")
