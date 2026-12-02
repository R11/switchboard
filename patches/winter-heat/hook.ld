/* .text: WHIP.BIN's tail (the game's IP is 0x1400 bytes, copied with the tail to 0x06002000; the mailbox is its last
   8 bytes). .text2: 00EXEC.EXE's fill at 0x06018000-0x06018D74, which no code addresses. bss lies in the IP's security
   code and AIP, dead once hook_boot runs. */
ENTRY(_hook_boot)
SECTIONS
{
    . = 0x06003400;
    _hook_start = .;
    .text : { *(.text.hook_synch) *(.text.*) *(.text) *(.rodata*) }
    .data : { *(.data*) }
    _hook_end = .;
    .text2 0x06018000 : { _text2 = .; *(.text2*) _text2_end = .; }
    .bss 0x06002A00 (NOLOAD) : { _bss_start = .; *(.bss.S) *(.bss*) *(COMMON) . = ALIGN(4); _bss_end = .; }
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
_hook_max = DEFINED(_MB_HARNESS) ? 0x06003E00 : 0x06003FF8;      /* rig/lsharness.py's mailbox, else the switchboard's */
_text2_max = 0x06018D74;        /* the end of 00EXEC.EXE's fill */
_bss_max = 0x06003400;          /* the hook's code */
ASSERT(_hook_end <= _hook_max, "hook code runs into the mailbox")
ASSERT(_text2_end <= _text2_max, "hook .text2 past 00EXEC.EXE's fill")
ASSERT(_bss_end <= _bss_max, "hook bss runs into its code")
