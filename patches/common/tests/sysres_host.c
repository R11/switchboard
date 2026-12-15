/* Host build of lsnet.h's ls_sysres for test_lsnet.py: argv[1] the word at 0x0600026C (hex), argv[2] "sealed" or
 * "broken" for the stub home, or "lite", "lite-bad" for the switchboard's mark at 0x060003C0. Prints each register
 * access in order ("mask", "r32 A", "jmp A", "jsr A", "w16 A V", "w32 A V", "tx V", "halt"; the home's reads are not
 * printed) and stops at the jump or the halt.
 * -DLS_NO_GUARD builds it as a hook without the return to Aether; -DLS_IGR_DIAG with the report. argv[3] runs
 * ls_leave_watch instead. */
#include <setjmp.h>
#include <stdio.h>
#include <stdlib.h>

#define LS_HOST
#define LS_HOST_SYSRES
#define LS_SEATS 2
#define LS_PADW 2

static jmp_buf done;
static unsigned long execdmp;
static unsigned int home[0x152];
static int lite;

static unsigned char ls_rd(int r) { return r == 20 ? 0x60 : 0; }
static void ls_wr(unsigned char v) { printf("tx %02x\n", v); }

static __attribute__((unused)) unsigned long r32(unsigned long a)
{
    if (a >= 0x06002800 && a < 0x06002D48)
        return home[(a - 0x06002800) / 4];
    printf("r32 %08lx\n", a);
    if (lite && a == 0x060003C0)
        return lite == 2 ? 0x4C495446 : 0x4C495445;
    if (lite && a == 0x060003C4)
        return lite == 2 ? 0 : ~0x4C495445UL & 0xFFFFFFFF;
    return a == 0x0600026C ? execdmp : 0xDEADBEEF;
}

static __attribute__((unused)) void jsr(unsigned long a)
{
    printf("jsr %08lx\n", a);      /* the stub returns: its reset did not take */
}

static void __attribute__((noreturn)) halt(void)
{
    printf("halt\n");
    longjmp(done, 1);
}

static void __attribute__((noreturn, unused)) jmp(unsigned long a)
{
    printf("jmp %08lx\n", a);
    longjmp(done, 1);
}

#define LS_MASK_ALL() printf("mask\n")
#define LS_R32(a) r32((unsigned long)(a))
#define LS_JSR(a) jsr((unsigned long)(a))
#define LS_W16(a, v) printf("w16 %08lx %04x\n", (unsigned long)(a), (unsigned)(v))
#define LS_W32(a, v) printf("w32 %08lx %08lx\n", (unsigned long)(a), (unsigned long)(v))
#define LS_HALT() halt()
#define LS_JMP(a) jmp((unsigned long)(a))

#include "../lsnet.h"

static unsigned long ls_hash(void)
{
    return 0;
}

int main(int argc, char **argv)
{
    unsigned int i, s = 0;
    execdmp = argc > 1 ? strtoul(argv[1], NULL, 16) : 0;
    for (i = 0; i + 1 < 0x152; i++)
        s += home[i] = 0x2F00u * i + 0x4F22u;
    home[0x151] = 0xFFFFFFA5u - s;
    if (argc > 2 && argv[2][0] == 'b')
        home[17] ^= 0x100u;
    if (argc > 2 && argv[2][0] == 'l')
        lite = argv[2][4] == '-' ? 2 : 1;
    if (argc > 3) {                 /* argv[3]: A+B+C+Start held (1) or not (0) per field; argv[4] "off": no session */
        S.seats = argc > 4 ? 0 : 2;
        if (!setjmp(done))
            for (i = 0; argv[3][i]; i++) {
                printf("field %u\n", i);
                ls_leave_watch(argv[3][i] == '1');
            }
        return 0;
    }
    if (!setjmp(done))
        ls_sysres();
    return 0;
}
