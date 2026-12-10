/* Host build of lsnet.h's ls_sysres for test_lsnet.py: argv[1] the word at 0x0600026C (hex). Prints each register
 * access in order ("mask", "r32 A", "w16 A V", "jmp A", "r8 A", "w8 A V") and stops at the jump or the COMREG write.
 * SMPC SF reads busy (1) twice, then 0. -DLS_NO_GUARD builds it as a hook without the return to Aether. */
#include <setjmp.h>
#include <stdio.h>
#include <stdlib.h>

#define LS_HOST
#define LS_HOST_SYSRES
#define LS_SEATS 2
#define LS_PADW 2

static jmp_buf done;
static unsigned long execdmp;
static int sf_busy = 2;

static unsigned char ls_rd(int r) { (void)r; return 0; }
static void ls_wr(unsigned char v) { (void)v; }

static __attribute__((unused)) unsigned long r32(unsigned long a)
{
    printf("r32 %08lx\n", a);
    return a == 0x0600026C ? execdmp : 0xDEADBEEF;
}

static unsigned char r8(unsigned long a)
{
    printf("r8 %08lx\n", a);
    return a == 0x20100063 && sf_busy-- > 0;
}

static void w8(unsigned long a, unsigned char v)
{
    printf("w8 %08lx %02x\n", a, v);
    if (a == 0x2010001F)
        longjmp(done, 1);
}

static void __attribute__((noreturn, unused)) jmp(unsigned long a)
{
    printf("jmp %08lx\n", a);
    longjmp(done, 1);
}

#define LS_MASK_ALL() printf("mask\n")
#define LS_R8(a) r8((unsigned long)(a))
#define LS_W8(a, v) w8((unsigned long)(a), (v))
#define LS_R32(a) r32((unsigned long)(a))
#define LS_W16(a, v) printf("w16 %08lx %04x\n", (unsigned long)(a), (unsigned)(v))
#define LS_JMP(a) jmp((unsigned long)(a))

#include "../lsnet.h"

static unsigned long ls_hash(void)
{
    return 0;
}

int main(int argc, char **argv)
{
    execdmp = argc > 1 ? strtoul(argv[1], NULL, 16) : 0;
    if (!setjmp(done))
        ls_sysres();
    return 0;
}
