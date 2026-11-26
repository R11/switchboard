/* Image replaces XBAND.BIN (loaded at 0x06006000). mkdisc.py appends the
   payload at __payload; .bss lives apart so it cannot overlap the payload. */
OUTPUT_FORMAT("elf32-sh")
OUTPUT_ARCH(sh)
ENTRY(start)

SECTIONS
{
    . = 0x06006000;
    .text   : { KEEP(*(.text.start)) *(EXCLUDE_FILE(*satboot.o) .text .text.*) }
    .rodata : { *(EXCLUDE_FILE(*satboot.o) .rodata .rodata.*) }
    .data   : { *(EXCLUDE_FILE(*satboot.o) .data .data.*) }
    . = ALIGN(4);
    /* satlaunch.c copies .low to 0x002F0000 before the BIOS boot overwrites this image */
    .low 0x002F0000 : AT(ALIGN(ADDR(.data) + SIZEOF(.data), 4)) {
        ___low_start = .;
        *satboot.o(.text .text.* .rodata .rodata.* .data .data.*)
        . = ALIGN(4);
        ___low_end = .;
    }
    ___low_load = LOADADDR(.low);
    ___payload = ___low_load + SIZEOF(.low);   /* C symbol __payload */

    . = 0x06080000;
    .bss (NOLOAD) : {
        __bss_start = .;
        *(.bss .bss.* COMMON)
        . = ALIGN(4);
        __bss_end = .;
    }
    /DISCARD/ : { *(.comment) }
}
