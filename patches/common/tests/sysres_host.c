/* Host build of lsnet.h's ls_sysres for test_lsnet.py: argv[1] the word at 0x0600026C (hex), argv[2] "sealed" or
 * "broken" for the stub home, then optional argv[3] the commands the console ignores before one resets it (0),
 * argv[4] SMPC SR (hex, 0; bit 5: an INTBACK continuing), argv[5] the scan line it starts on (0), argv[6] "stuck" for
 * an SMPC whose SF never clears (its reads not printed). Prints each register access in order ("mask", "r32 A",
 * "w16 A V", "jmp A", "r8 A", "w8 A V", "tx V"; the home's and TVSTAT's reads are not printed) and stops at the jump
 * or the command that resets.
 * Every read is a tick; a line is 4 ticks, HBLANK its last; V-BLANK lines 224-262 of 263. Once TVSTAT was read, each
 * COMREG write also prints "at FRAME HBL", HBL the HBLANK-IN edges since the last V-BLANK-IN. SMPC SF reads busy (1)
 * twice, then 0, and 3 times after an ignored command or an INTBACK break. -DLS_NO_GUARD builds it as a hook without
 * the return to Aether; -DLS_IGR_DIAG with the report; -DLS_SYSRES_SHORT with the old single SYSRES. */
#include <setjmp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define LS_HOST
#define LS_HOST_SYSRES
#define LS_SEATS 2
#define LS_PADW 2

#define VLINE 224
#define LINES 263

static jmp_buf done;
static unsigned long execdmp, tick;
static int sf_busy = 2, stuck, ignored, tv_read;
static unsigned char sr;
static unsigned int home[0x152];

static unsigned char ls_rd(int r) { return r == 20 ? 0x60 : 0; }
static void ls_wr(unsigned char v) { printf("tx %02x\n", v); }

static __attribute__((unused)) unsigned long r32(unsigned long a)
{
    if (a >= 0x06002800 && a < 0x06002D48)
        return home[(a - 0x06002800) / 4];
    printf("r32 %08lx\n", a);
    return a == 0x0600026C ? execdmp : 0xDEADBEEF;
}

static unsigned char r8(unsigned long a)
{
    tick++;
    if (!stuck)
        printf("r8 %08lx\n", a);
    if (a == 0x20100061)
        return sr;
    return a == 0x20100063 && (stuck || sf_busy-- > 0);
}

static __attribute__((unused)) unsigned short r16(unsigned long a)
{
    unsigned long t = tick++, line = t / 4 % LINES;

    if (a != 0x25F80004) {
        printf("r16 %08lx\n", a);
        exit(2);
    }
    tv_read = 1;
    return (unsigned short)((line >= VLINE ? 8 : 0) | (t % 4 == 3 ? 4 : 0));
}

/* the frame of the last V-BLANK-IN (line 224's first tick) and the HBLANK-IN edges (a line's last tick) since, now */
static void at(void)
{
    unsigned long t = tick, line = t / 4 % LINES, since = line >= VLINE ? line - VLINE : line + LINES - VLINE;

    printf("at %lu %lu\n", (t / 4 - since) / LINES, since + (t % 4 == 3));
}

static void w8(unsigned long a, unsigned char v)
{
    printf("w8 %08lx %02x\n", a, v);
    if (a == 0x20100001 && v == 0x40) {
        sr &= (unsigned char)~0x20;
        sf_busy = 3;
    }
    if (a == 0x2010001F) {
        if (tv_read)
            at();
        if (ignored-- <= 0)
            longjmp(done, 1);
        sf_busy = 3;
    }
}

static void __attribute__((noreturn, unused)) jmp(unsigned long a)
{
    printf("jmp %08lx\n", a);
    longjmp(done, 1);
}

#define LS_MASK_ALL() printf("mask\n")
#define LS_R8(a) r8((unsigned long)(a))
#define LS_W8(a, v) w8((unsigned long)(a), (v))
#define LS_R16(a) r16((unsigned long)(a))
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
    unsigned int i, s = 0;
    execdmp = argc > 1 ? strtoul(argv[1], NULL, 16) : 0;
    ignored = argc > 3 ? atoi(argv[3]) : 0;
    sr = (unsigned char)(argc > 4 ? strtoul(argv[4], NULL, 16) : 0);
    tick = argc > 5 ? 4 * strtoul(argv[5], NULL, 10) : 0;
    stuck = argc > 6 && !strcmp(argv[6], "stuck");
    for (i = 0; i + 1 < 0x152; i++)
        s += home[i] = 0x2F00u * i + 0x4F22u;
    home[0x151] = 0xFFFFFFA5u - s;
    if (argc > 2 && argv[2][0] == 'b')
        home[17] ^= 0x100u;
    if (!setjmp(done))
        ls_sysres();
    return 0;
}
