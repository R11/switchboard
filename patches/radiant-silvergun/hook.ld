/* hook.bin goes at RSIP.BIN offset 0xE40: the entry stub in the IP tail, then the body in the IP's second page, which
   the stub copies to 0x06042280 (0BIOS bss ends at 0x0604227C, overlays load at 0x06043000); .text2 follows it there
   and hook_boot copies it above the bss, in the IP's dead security code. */
ENTRY(_hook_entry)
SECTIONS
{
    .tail 0x06002E40 : { _tail = .; *(.text.hook_entry) _tail_end = .; }
    . = 0x06042280;
    _hook_start = .;
    .text : AT(0x06003000) { *(.text.hook_boot) *(.text.*) *(.text) *(.rodata*) *(.data*) . = ALIGN(4); }
    _hook_end = .;
    _hook_load = LOADADDR(.text);
    .text2 0x06002520 : AT(LOADADDR(.text) + SIZEOF(.text)) { _text2 = .; *(.text2*) . = ALIGN(4); _text2_end = .; }
    _text2_load = LOADADDR(.text2);
    .bss 0x06002280 (NOLOAD) : { _bss_start = .; *(.bss.S) *(.bss*) *(COMMON) . = ALIGN(4); _bss_end = .; }
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
_hook_max = 0x06043000;         /* the overlay base */
_tail_max = 0x06002FF8;         /* the mailbox */
_bss_max = 0x06002800;          /* Aether's stub (and the rig's mailbox) */
ASSERT(_hook_end <= _hook_max, "hook body runs into the overlays")
ASSERT(_tail_end <= _tail_max, "entry stub runs into the mailbox")
ASSERT(_bss_end <= _text2, "hook bss runs into .text2")
ASSERT(_text2_end <= _bss_max, "hook .text2 runs into Aether's stub")
ASSERT(_text2_load + (_text2_end - _text2) <= 0x06003FF8, "hook body and .text2 do not fit the IP's second page")
