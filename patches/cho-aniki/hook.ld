/* In CHOIP.BIN's tail: the retail IP grown to 0x2000 bytes, copied to 0x06002000. The IP's own boot code uses
   0x06003184-0x060031F3 as work RAM, so the hook starts at 0x06003200; the mailbox is the last 8 bytes. The bss is in
   0x0600A000-0x0600AFFF: no load of 0KRNL.BIN points below 0x0600BF00 and a canary there stayed whole through the title,
   two players, stage 1, a boss and a continue (NOTES.md, Hook home); the game's stack reached 0x0600FD00. */
ENTRY(_hook_boot)
SECTIONS
{
    . = 0x06003200;
    _hook_start = .;
    .text : { *(.text*) *(.rodata*) }
    .data : { *(.data*) }
    _hook_end = .;
    .bss 0x0600A000 (NOLOAD) : { _bss_start = .; *(.bss*) *(COMMON) . = ALIGN(4); _bss_end = .; }
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
_hook_max = 0x06003FF8;         /* the mailbox */
_bss_max = 0x0600B000;
ASSERT(_hook_end <= _hook_max, "hook code runs into the mailbox")
ASSERT(_bss_end <= _bss_max, "hook bss runs past its window")
