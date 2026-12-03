/* ker_load_orig: the kernel load routine's six pushes at 0x06004BE8 (2F86 2F96 2FA6 2FB6 2FE6 4F22), then 0x06004BF4;
 * r4-r7 and PR untouched, r0 free (the original reloads it at 0x06004BFA). */
        .text
        .align  2
        .global _ker_load_orig
_ker_load_orig:
        mov.l   r8, @-r15
        mov.l   r9, @-r15
        mov.l   r10, @-r15
        mov.l   r11, @-r15
        mov.l   r14, @-r15
        sts.l   pr, @-r15
        mov.l   1f, r0
        jmp     @r0
        nop
        .align  2
1:      .long   0x06004BF4

/* ker_sel_synch: the VS select loop's slSynch (pool 0x06020850): ker_sel_frame(r14, the select's locals), then
 * ker_synch(). */
        .align  2
        .global _ker_sel_synch
_ker_sel_synch:
        sts.l   pr, @-r15
        sts.l   mach, @-r15             /* D25: the SHC caller keeps MACH/MACL */
        sts.l   macl, @-r15
        mov.l   2f, r0
        jsr     @r0
        mov     r14, r4
        mov.l   3f, r0
        jsr     @r0
        nop
        lds.l   @r15+, macl
        lds.l   @r15+, mach
        lds.l   @r15+, pr
        rts
        nop
        .align  2
2:      .long   _ker_sel_frame
3:      .long   _ker_synch

#ifdef KER_ATAN2_FIX
/* K10a's atan2(0,0) fix (r0 = atan2+0xC): 0 for (0,0), whose original reads its table out of range (a per-console
 * value); else the six replaced instructions, then atan2+0xC. No call, no MACH/MACL. */
        .align  2
        .global _ker_atan2_thunk
_ker_atan2_thunk:
        mov     r4, r1
        or      r5, r1
        tst     r1, r1
        bf      1f
        rts
        mov     #0, r0
1:      mov     #0, r1
        cmp/pz  r4
        bt      2f
        neg     r4, r4
        mov     #4, r1
2:      jmp     @r0
        cmp/pz  r5
#endif

#ifdef KER_R1_FIX
/* ker_g5_rand (K11's GAME5 fix): slRandom 0x06012270's LCG for GAME5's per-VBL hook on a private word, so only lockstep
 * code draws the lockstep RNG 0x060FFF3C. In the VBL interrupt: no call, MACL kept, only r0/r1/r3 change. */
        .align  2
        .global _ker_g5_rand
_ker_g5_rand:
        mov.l   r2, @-r15
        mov.l   4f, r2
        mov.l   5f, r1
        mov.l   @r2, r0
        sts     macl, r3
        mul.l   r1, r0
        mov.l   6f, r1
        sts     macl, r0
        add     r1, r0
        mov.l   r0, @r2
        swap.w  r0, r1
        shlr16  r0
        lds     r3, macl
        shll    r1
        mov     #0, r1
        mov.l   @r15+, r2
        rts
        addc    r1, r0
        .align  2
4:      .long   _ker_g5_seed
5:      .long   0x41C64E6D
6:      .long   0x00003039

        .data
        .align  2
        .global _ker_g5_seed
_ker_g5_seed:
        .long   0x4B455231
#endif
