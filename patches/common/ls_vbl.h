/* An interrupt handler chained in front of one SCU vector (Keriotosse's V-Blank-IN chain): ls_vbl_isr calls the hook's
 * ls_vbl_core(), then enters the handler it displaced with that handler's [PC][SR] frame intact. Include after lsnet.h.
 * LS_VBL_NO_MAC: the hook's code never touches MACH/MACL, so the handler does not save them. */
#ifndef LS_VBL_H
#define LS_VBL_H

#define LS_VEC_VBLANK_IN  0x40u
#define LS_VEC_VBLANK_OUT 0x41u
#ifdef LS_VBL_NO_MAC
#define LS_VBL_PUSH_MAC ""
#define LS_VBL_POP_MAC  ""
#else
#define LS_VBL_PUSH_MAC "  sts.l mach,@-r15\n  sts.l macl,@-r15\n"
#define LS_VBL_POP_MAC  "  lds.l @r15+,macl\n  lds.l @r15+,mach\n"
#endif

void (*volatile ls_vbl_orig)(void);
void ls_vbl_isr(void);
void ls_vbl_core(void);

__asm__(".text\n"
        ".align 2\n"
        ".global _ls_vbl_isr\n"
        "_ls_vbl_isr:\n"
        "  add #-8,r15\n"
        "  mov.l r0,@-r15\n  mov.l r1,@-r15\n  mov.l r2,@-r15\n  mov.l r3,@-r15\n"
        "  mov.l r4,@-r15\n  mov.l r5,@-r15\n  mov.l r6,@-r15\n  mov.l r7,@-r15\n"
        "  sts.l pr,@-r15\n"
        LS_VBL_PUSH_MAC
        "  mov.l 1f,r0\n"
        "  jsr @r0\n"
        "  nop\n"
        LS_VBL_POP_MAC
        "  lds.l @r15+,pr\n"
        "  mov.l @r15+,r7\n  mov.l @r15+,r6\n  mov.l @r15+,r5\n  mov.l @r15+,r4\n"
        "  mov.l @r15+,r3\n  mov.l @r15+,r2\n"
        "  mov.l 2f,r0\n"
        "  mov.l @r0,r0\n"
        "  tst r0,r0\n"
        "  bt 3f\n"
        "  mov.l r0,@(8,r15)\n"
        "  stc sr,r0\n"
        "  mov.l r0,@(12,r15)\n"
        "  mov.l @r15+,r1\n"
        "  mov.l @r15+,r0\n"
        "  rte\n"
        "  nop\n"
        "3:\n"
        "  mov.l @r15+,r1\n"
        "  mov.l @r15+,r0\n"
        "  add #8,r15\n"
        "  rte\n"
        "  nop\n"
        "  .align 2\n"
        "1: .long _ls_vbl_core\n"
        "2: .long _ls_vbl_orig\n");

/* Chains ls_vbl_isr onto vector vec unless it is there already: call it every step, since a game may set the vector
   again. One vector per hook. */
LS_FN void ls_vbl_chain(unsigned long vec)
{
    unsigned long sr = ls_mask_irq(), vbr, slot, cur;

    __asm__ volatile("stc vbr,%0" : "=r"(vbr));
    slot = vbr + (vec << 2);
    cur = *(volatile unsigned long *)(slot | 0x20000000UL);
    if (cur != (unsigned long)ls_vbl_isr) {
        ls_vbl_orig = (void (*)(void))cur;
        *(volatile unsigned long *)slot = (unsigned long)ls_vbl_isr;
        *(volatile unsigned long *)(slot | 0x20000000UL) = (unsigned long)ls_vbl_isr;
    }
    ls_unmask_irq(sr);
}

#ifdef LS_READ2
/* The second read from ls_vbl_core: masked, so no other interrupt's read can land inside it. */
LS_FN void ls_vbl_read2(void)
{
    unsigned long sr = ls_mask_irq();

    ls_read2();
    ls_unmask_irq(sr);
}
#endif
#endif
