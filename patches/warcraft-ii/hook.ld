/* RC2's library slot: its stub copies 0x21B0 bytes of /RALLY/0 to 0x002D0200, then the XOS header over the first 0x80
   (mkwc2.py checks the stub's tables). The bss lies in the stub-zeroed LWRAM tail above the glue and the mailbox. */
SECTIONS
{
    .hdr 0x002D0200 : { _hook_start = .; BYTE(0); . = 0x80; }    /* the XOS header the stub restores here */
    .table 0x002D0280 : { KEEP(*(.table)) }
    .fixed 0x002D0400 : { KEEP(*(.fixed)) }
    .text 0x002D0430 : { *(.text*) *(.rodata*) }
    .data : { *(.data*) }
    _image_end = .;
    _hook_end = .;
    .bss 0x002E6000 (NOLOAD) : { _bss_start = .; *(.bss*) *(COMMON) }
    _bss_end = .;
    /DISCARD/ : { *(.comment) *(.eh_frame*) }
}
_hook_max = 0x002D23B0;         /* RC2's library copy (0x002D0200 + 0x21B0) */
_bss_max = 0x002F0000;
ASSERT(_image_end <= _hook_max, "library past RC2's library copy (0x002D0200 + 0x21B0)")
ASSERT(SIZEOF(.table) == 0x80, "dispatch table: 32 entries")
ASSERT(_bss_end <= _bss_max, "library bss past its share of the free tail")
