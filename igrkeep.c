/* igrkeep.c - see igrkeep.h. The restore mirrors Aether's own arming hook (menu/launcher/igr.c): it runs as the IP's
 * read vector, after the logo is decompressed from the stub's home and before the first read. */
#include "igrkeep.h"
#include "patches/common/igrdiag.h"

#ifdef IGR_HOST
#include "igrkeep_host.h"
#else
#define REG32(a) (*(volatile uint32_t *)(a))
#define REG8(a) (*(volatile uint8_t *)(a))
#define IGR_RESTORE_CELL ((uint32_t)&igr_restore_ptr)
#define W32(a, v) (REG32(a) = (v))
#endif

#define IGR_CELL 0x06002270u
#define UART_THR 0x25895001u
#define UART_LSR 0x25895015u
#define UART_QUIRK 0x2582503Du

uint32_t igr_stub_copy[IGR_STUB_LONGS];
uint32_t igr_kept;
uint32_t igr_seen[4], igr_why;
#ifndef IGR_HOST
void (*const igr_restore_ptr)(void) = igr_restore;
#endif

static uint32_t copy_sum(void)
{
    uint32_t i, s = 0;
    for (i = 0; i < IGR_STUB_LONGS; i++) s += igr_stub_copy[i];
    return s;
}

int igr_keep(void)
{
    uint32_t i;
    igr_kept = 0;
    for (i = 0; i < IGR_STUB_LONGS; i++) igr_stub_copy[i] = REG32(IGR_STUB_ADDR + 4u * i);
    igr_seen[0] = REG32(IGR_EXECDMP_CELL);
    igr_seen[1] = copy_sum();
    igr_seen[2] = igr_stub_copy[0];
    igr_seen[3] = igr_stub_copy[IGR_STUB_LONGS - 1];
    igr_why = igr_seen[0] != IGR_GUARD_ADDR ? IGR_WHY_NO_GUARD : igr_seen[1] != IGR_SEAL ? IGR_WHY_SEAL : IGR_WHY_KEPT;
    igr_kept = igr_why == IGR_WHY_KEPT;
    return (int)igr_kept;
}

int igr_diag_keep_line(char* out, uint32_t front)
{
    unsigned int v[5] = { igr_seen[0], igr_seen[1], igr_seen[2], igr_seen[3], front << 8 | igr_why };
    return igr_diag_fmt(out, '1', v, 5);
}

static uint8_t uart_lsr(void)
{
    uint8_t v = REG8(UART_LSR);
    REG8(UART_QUIRK) = 0;
    return v;
}

/* Interrupts masked, after the handover: each byte waits for THRE, then the line for TEMT (bounded). */
void igr_diag_launch(void)
{
    char line[IGR_DIAG_MAX];
    unsigned int v[4] = { REG32(IGR_CELL), REG32(IGR_EXECDMP_CELL), IGR_RESTORE_CELL, copy_sum() };
    int i, n = igr_diag_fmt(line, '2', v, 4);
    uint32_t t;
    for (i = 0; i < n; i++) {
        for (t = 200000; t && !(uart_lsr() & 0x20); t--) ;
        REG8(UART_THR) = (uint8_t)line[i];
        REG8(UART_QUIRK) = 0;
    }
    for (t = 200000; t && !(uart_lsr() & 0x40); t--) ;
}

int igr_lite_mark(void)
{
    uint32_t i;
    if (REG32(IGR_EXECDMP_CELL) == IGR_GUARD_ADDR) return 0;
    for (i = 0; i < IGR_LITE_STUB_LONGS; i++) W32(IGR_GUARD_ADDR + 8u + 4u * i, igr_lite_stub[i]);
    W32(IGR_GUARD_ADDR, IGR_LITE_MARK);
    W32(IGR_GUARD_ADDR + 4u, ~IGR_LITE_MARK);
    return 1;
}

uint32_t igr_read_vector(uint32_t read)
{
    return igr_kept && read == IGR_FLD ? IGR_RESTORE_CELL : read;
}

#ifndef IGR_HOST
/* The security code calls *(*(0x06002270)). r0-r3 only, so pr and the read's arguments pass through to *(IGR_FLD). */
__asm__(
    "    .section .text.igr_restore,\"ax\",@progbits\n"
    "    .global _igr_restore\n"
    "    .align 2\n"
    "_igr_restore:\n"
    "    mov.l   1f,r1\n"
    "    mov.l   2f,r2\n"
    "    mov.w   3f,r3\n"
    "4:  mov.l   @r1+,r0\n"
    "    mov.l   r0,@r2\n"
    "    dt      r3\n"
    "    bf.s    4b\n"
    "    add     #4,r2\n"
    "    mov.l   5f,r0\n"
    "    mov.l   6f,r1\n"
    "    mov.l   r0,@r1\n"
    "    mov.l   @r0,r0\n"
    "    jmp     @r0\n"
    "    nop\n"
    "    .align 2\n"
    "1:  .long   _igr_stub_copy\n"
    "2:  .long   0x06002800\n"
    "5:  .long   0x00200000\n"
    "6:  .long   0x06002270\n"
    "3:  .word   0x0152\n"
    "    .text\n");

/* Copied to 0x060003C8 and called by ls_sysres: SYSRES, a pending INTBACK broken first (then SF again), as satret.c's
 * sysres(); again (3 tries) only while the console runs. Position-independent, r0 r1 r3 r6 and GBR only; exactly 56
 * bytes. A break can leave SR's NPE set (Beetle does), so the SYSRES goes in the same try. */
__asm__(
    "    .section .text.igr_lite_stub,\"ax\",@progbits\n"
    "    .global _igr_lite_stub\n"
    "    .global _igr_lite_stub_end\n"
    "    .align 2\n"
    "_igr_lite_stub:\n"
    "    mov.l   1f,r1\n"
    "    ldc     r1,gbr\n"
    "    mov     #3,r6\n"
    "2:  mov.b   @(0x63,gbr),r0\n"         /* SF */
    "    tst     #1,r0\n"
    "    bf      2b\n"
    "    mov.b   @(0x61,gbr),r0\n"         /* SR: an INTBACK still continuing */
    "    tst     #0x20,r0\n"
    "    bt      3f\n"
    "    mov     #0x40,r0\n"
    "    mov.b   r0,@(1,gbr)\n"            /* IREG0: break it */
    "3:  mov.b   @(0x63,gbr),r0\n"         /* SF */
    "    tst     #1,r0\n"
    "    bf/s    3b\n"
    "    mov     #1,r0\n"
    "    mov.b   r0,@(0x63,gbr)\n"
    "    mov     #13,r0\n"
    "    mov.b   r0,@(0x1F,gbr)\n"         /* COMREG: SYSRES */
    "    mov     #0x40,r3\n"
    "    shll16  r3\n"
    "6:  dt      r3\n"
    "    bf      6b\n"
    "    dt      r6\n"
    "    bf      2b\n"
    "    rts\n"
    "    nop\n"
    "    .align 2\n"
    "1:  .long   0x20100000\n"
    "_igr_lite_stub_end:\n"
    "    .text\n");
#endif
