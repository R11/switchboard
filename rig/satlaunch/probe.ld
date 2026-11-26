/* 1st read file at 0x06010000 (lobby/mkdisc.py); .low is copied to 0x002F0000 before the boot. */
OUTPUT_FORMAT("elf32-sh")
OUTPUT_ARCH(sh)
ENTRY(start)

SECTIONS
{
    . = 0x06010000;
    .text   : { KEEP(*(.text.start)) *(EXCLUDE_FILE(*cdb.o *boot.o) .text .text.*) }
    .rodata : { *(EXCLUDE_FILE(*cdb.o *boot.o) .rodata .rodata.*) }
    .data   : { *(EXCLUDE_FILE(*cdb.o *boot.o) .data .data.*) }
    . = ALIGN(4);
    .low 0x002F0000 : AT(ALIGN(ADDR(.data) + SIZEOF(.data), 4)) {
        ___low_start = .;
        *cdb.o(.text .text.* .rodata .rodata.* .data .data.*)
        *boot.o(.text .text.* .rodata .rodata.* .data .data.*)
        . = ALIGN(4);
        ___low_end = .;
    }
    ___low_load = LOADADDR(.low);
    . = 0x06080000;
    .bss (NOLOAD) : {
        __bss_start = .;
        *(.bss .bss.* COMMON)
        . = ALIGN(4);
        __bss_end = .;
    }
    /DISCARD/ : { *(.comment) }
}
