/* xos_launch.c - the state XBAND OS (H7 XBAND.BIN 0x06027904 / 0x060A34EC)
 * leaves behind, rebuilt from our own image. */

#include <string.h>

#include "xos_launch.h"
#include "igrkeep.h"

#define U8(a)  (*(volatile uint8_t*)(a))
#define U16(a) (*(volatile uint16_t*)(a))
#define U32(a) (*(volatile uint32_t*)(a))

#define IP_ADDR          0x06002000u
#define IP_ENTRY         0x06002100u
#define IP_HOOK          0x06002270u   /* the IP calls through this word */
#define FLD_ADDR         0x00200000u
#define BIOS_IP_COPY     0x06000C00u
#define BIOS_IP_PARAMS   0x060002A0u
#define BIOS_BOOT_DIR    0x06000CCCu
#define CCR              0xFFFFFE92u

/* XBAND OS kept these strings in its low-RAM heap (0x002E2D0F-0x002E2FA5). */
#define INIT_STR_ADDR    0x002E2E00u
#define REDIAL_STR_ADDR  0x002E2F80u

typedef void (*bios2_fn)(uint32_t, uint32_t);
#define BIOS_SLOT_300(n, f) ((*(bios2_fn*)0x06000300u)((n), (f)))
#define BIOS_SLOT_310(n, f) ((*(bios2_fn*)0x06000310u)((n), (f)))
#define SYS_CHGSCUIM(a, o)  ((*(bios2_fn*)0x06000344u)((a), (o)))

static void put32(uint8_t* p, uint32_t v)
{
    p[0] = (uint8_t)(v >> 24); p[1] = (uint8_t)(v >> 16);
    p[2] = (uint8_t)(v >> 8);  p[3] = (uint8_t)v;
}

void xos_build_record(const xos_launch_t* p, uint8_t rec[XOS_RECORD_SIZE],
                      uint32_t redial_addr, uint32_t init_addr)
{
    size_t ln = strlen(p->local_name), rn = strlen(p->remote_name);
    uint32_t local_off = 0x30, remote_off = 0x30 + (uint32_t)ln + 1;

    memset(rec, 0, XOS_RECORD_SIZE);
    put32(rec + 0x00, p->seed);
    put32(rec + 0x04, p->game_id);
    put32(rec + 0x1C, p->redial_cmd ? redial_addr : 0);
    put32(rec + 0x20, XOS_LIB_ADDR + local_off);
    put32(rec + 0x24, XOS_LIB_ADDR + remote_off);
    rec[0x28] = 2;                       /* XBNetworkGame */
    rec[0x29] = p->master ? 1 : 0;
    rec[0x2A] = p->keep_call ? 0 : 1;    /* hang up in XBReadyToExit */
    rec[0x2B] = 4;                       /* redial attempts */
    put32(rec + 0x2C, init_addr);
    if (remote_off + rn + 1 <= XOS_RECORD_SIZE) {
        memcpy(rec + local_off, p->local_name, ln);
        memcpy(rec + remote_off, p->remote_name, rn);
    }
}

static void put_str(uint32_t addr, const char* s)
{
    size_t n = strlen(s);
    if (n > 0x7D) n = 0x7D;
    memcpy((void*)addr, s, n);
    U8(addr + n) = '\r';
    U8(addr + n + 1) = 0;
}

static void __attribute__((noreturn)) enter_ip(void)
{
    __asm__ volatile(
        "mov.l  1f, r15\n\t"
        "mov.l  2f, r0\n\t"
        "jsr    @r0\n\t"
        "nop\n"
        "3:\n\t"
        "bra    3b\n\t"
        "nop\n\t"
        ".align 2\n"
        "1: .long 0x06002000\n"
        "2: .long 0x06002100\n"
        ::: "memory");
    __builtin_unreachable();
}

void xos_launch(const xos_launch_t* p)
{
    uint8_t rec[XOS_RECORD_SIZE];

    __asm__ volatile("ldc %0,sr" : : "r"(0xF0u) : "memory");

    put_str(INIT_STR_ADDR, p->init_cmd);
    if (p->redial_cmd) put_str(REDIAL_STR_ADDR, p->redial_cmd);

    memcpy((void*)XOS_LIB_ADDR, p->lib, p->lib_size);
    if (!p->local_game) {
        xos_build_record(p, rec, REDIAL_STR_ADDR, INIT_STR_ADDR);
        memcpy((void*)XOS_LIB_ADDR, rec, XOS_RECORD_SIZE);

        /* XBAND OS stubs the XOS-simulation entries: 1.. up to the first zero. */
        volatile uint32_t* tbl = (volatile uint32_t*)(XOS_LIB_ADDR + 0x80);
        for (uint32_t i = 1; tbl[i] != 0; i++) tbl[i] = tbl[0];
    }

    SYS_CHGSCUIM(0xFFFFFFFFu, 0xFFFFu);
    BIOS_SLOT_300(0x40, 0); BIOS_SLOT_300(0x41, 0);
    BIOS_SLOT_300(0x42, 0); BIOS_SLOT_300(0x4D, 0);
    for (uint32_t n = 4; n <= 31; n++) BIOS_SLOT_310(n, 0);

    memcpy((void*)IP_ADDR, p->ip, p->ip_size);
    if (p->local_game) {                    /* after the IP: a mailbox may sit in its tail */
        U32(p->mailbox) = p->seed;
        U32(p->mailbox - 4) = p->session_seed;
        if (p->save_addr && p->save) {      /* the hook's layout: magic, data length, own, BupDir, data */
            int n = p->save_len > 36 ? p->save_len - 36 : 0;
            U32(p->save_addr) = 0x53415631u;
            U16(p->save_addr + 4) = (uint16_t)n;
            U16(p->save_addr + 6) = p->save_own;
            memcpy((void*)(p->save_addr + 8), p->save, (size_t)(n ? p->save_len : 0));
        }
    }
    memcpy((void*)BIOS_IP_COPY, (const void*)IP_ADDR, 0x100);
    memcpy((void*)BIOS_IP_PARAMS, (const void*)(IP_ADDR + 0xE0), 0x20);
    U8(BIOS_BOOT_DIR) = 1;
    U8(BIOS_BOOT_DIR + 1) = p->track;
    U16(BIOS_BOOT_DIR + 2) = p->dir_fid;
    memcpy((void*)FLD_ADDR, p->fld, p->fld_size);
    U32(IP_HOOK) = igr_read_vector(FLD_ADDR);
    if (p->local_game) igr_diag_launch();  /* the helper is in lockstep mode: a relayed call would pass it to the peer */

    U8(CCR) = (uint8_t)(U8(CCR) | 0x10);   /* purge: the IP region held XBAND's own IP */
    enter_ip();
}
