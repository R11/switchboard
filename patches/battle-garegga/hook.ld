/* GRIP.BIN's tail holds the image: copied with the IP's 0x2000 bytes to 0x06003200 (past the IP's boot work RAM,
   0x06003174-0x060031E5), the mailbox in its last 8 bytes. The game uses 0x06003000-0x06003FFF as a DMA staging
   buffer, so hook_entry copies the body to low RAM above the boot logos (to 0x002FD7FF) and the option screens' work
   (to 0x002F8FFF). bss and the shared save's header are in the IP's security code, dead once hook_boot runs. */
ENTRY(_hook_entry)
SECTIONS
{
    . = 0x06003200;
    _hook_start = .;
    .boot : { *(.boot) . = ALIGN(4); }
    _body_lma = .;
    .text 0x002FE000 : AT(_body_lma) { _body_start = .; *(.text*) *(.rodata*) *(.data*) . = ALIGN(4); _body_end = .; }
    _hook_end = _body_lma + SIZEOF(.text);
    .bss 0x06002100 (NOLOAD) : { _bss_start = .; *(.bss.S) *(.bss*) *(COMMON) . = ALIGN(4); _bss_end = .; }
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
_hook_max = 0x06003FF8;         /* the mailbox */
_body_max = 0x00300000;
_bss_max = 0x06002700;          /* the shared save's header (mkbgg.py SAVE_ADDR) */
ASSERT(_hook_end <= _hook_max, "hook image runs into the mailbox")
ASSERT(_body_end <= _body_max, "hook body runs past low RAM")
ASSERT(_bss_end <= _bss_max, "hook bss runs into the shared save")
