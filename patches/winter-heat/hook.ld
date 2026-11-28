/* .text: WHIP.BIN's tail (the game's IP is 0x1400 bytes, copied with the tail to 0x06002000; the mailbox is its last
   8 bytes). .text2: 00EXEC.EXE's fill at 0x06018000-0x06018D74, which no code addresses. bss lies in the IP's security
   code and AIP, dead once hook_boot runs. */
ENTRY(_hook_boot)
SECTIONS
{
    . = 0x06003400;
    .text : { *(.text.hook_synch) *(.text.*) *(.text) *(.rodata*) }
    .data : { *(.data*) }
    _hook_end = .;
    .text2 0x06018000 : { _text2 = .; *(.text2*) _text2_end = .; }
    .bss 0x06002A00 (NOLOAD) : { _bss_start = .; *(.bss.S) *(.bss*) *(COMMON) _bss_end = .; }
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
