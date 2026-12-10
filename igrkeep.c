/* igrkeep.c - see igrkeep.h. The restore mirrors Aether's own arming hook (menu/launcher/igr.c): it runs as the IP's
 * read vector, after the logo is decompressed from the stub's home and before the first read. */
#include "igrkeep.h"

#ifdef IGR_HOST
#include "igrkeep_host.h"
#else
#define REG32(a) (*(volatile uint32_t *)(a))
#define IGR_RESTORE_CELL ((uint32_t)&igr_restore_ptr)
#endif

uint32_t igr_stub_copy[IGR_STUB_LONGS];
uint32_t igr_kept;
#ifndef IGR_HOST
void (*const igr_restore_ptr)(void) = igr_restore;
#endif

int igr_keep(void)
{
    uint32_t i, s = 0;
    igr_kept = 0;
    if (REG32(IGR_EXECDMP_CELL) != IGR_GUARD_ADDR) return 0;
    for (i = 0; i < IGR_STUB_LONGS; i++) s += igr_stub_copy[i] = REG32(IGR_STUB_ADDR + 4u * i);
    igr_kept = s == IGR_SEAL;
    return (int)igr_kept;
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
#endif
