! LOADER (the disc's file "0") reads XBAND/XBAND.BIN to 0x06006000 and calls 0x06006002.

    .section .text.start
    .global start
    .word   0x0009
start:
    mov.l   .Lstack, r15
    mov.l   .Lsr_mask_all, r0
    ldc     r0, sr
    mov.l   .Lbss_start, r1
    mov.l   .Lbss_end, r2
    mov     #0, r0
1:  cmp/hs  r2, r1
    bt      2f
    mov.l   r0, @r1
    bra     1b
    add     #4, r1
2:  mov.l   .Lmain, r0
    jsr     @r0
    nop
3:  bra     3b
    nop

    .align 2
.Lstack:        .long 0x06100000
.Lsr_mask_all:  .long 0x000000F0
.Lbss_start:    .long __bss_start
.Lbss_end:      .long __bss_end
.Lmain:         .long _main
