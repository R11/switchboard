/* satcmd.c - libsatiator's CD block commands (public domain, James Laird-Wah) with every wait bounded. */
#include <stdint.h>
#include <string.h>
#include "satcmd.h"

#define DATA   (*(volatile uint32_t *)0x25818000u)
#define TVSTAT (*(volatile uint16_t *)0x25F80004u)

#ifndef SB_FRONT_AETHER
static int wait_bits(uint16_t bits, uint32_t spins)
{
    for (uint32_t i = 0; i < spins; i++)
        if (SATC_HIRQ & bits) return 0;
    return -1;
}
#else
#include "aether/screen.h"
/* FRONT=aether: the front end's frame clock goes on while we wait on the CD block (the knock on a disc that is not on
 * a Satiator, a scan of /online): screen_vblank() once a field, so the card keeps fading and pulsing. TVSTAT is read
 * between runs of 256 spins, so a wait's length in time is what it was. */
static int s_vb;

static int wait_bits(uint16_t bits, uint32_t spins)
{
    for (uint32_t i = 0; i < spins; ) {
        uint32_t n = spins - i < 256u ? spins - i : 256u;
        for (uint32_t k = 0; k < n; k++)                  /* the spin, unchanged inside */
            if (SATC_HIRQ & bits) return 0;
        i += n;
        int vb = (TVSTAT & 8u) != 0;
        if (vb && !s_vb) screen_vblank();
        s_vb = vb;
    }
    return -1;
}
#endif

int satc_cmd(uint16_t a, uint16_t b, uint16_t c, uint16_t d, uint16_t wait, uint32_t spins)
{
    SATC_HIRQ = (uint16_t)~(SATC_CMOK | wait);
    SATC_CR(0) = a; SATC_CR(1) = b; SATC_CR(2) = c; SATC_CR(3) = d;
    if (wait_bits(SATC_CMOK, SATC_SPINS)) return -1;
    return wait ? wait_bits(wait, spins) : 0;
}

void satc_cd_mode(void) { (void)satc_cmd(0x9300, 0x0001, 0, 0, SATC_MPED, SATC_SPINS); }

static int status(uint32_t *len)
{
    if (satc_cmd(0x9000, 0, 0, 0, 0, SATC_SPINS)) return SATC_TIMEOUT;
    if (len) *len = ((uint32_t)SATC_CR(2) << 16) | SATC_CR(3);
    return -(int)(SATC_CR(0) >> 8);
}

int satc_call(uint8_t op, uint8_t fd, uint16_t flags, uint32_t len, uint32_t *out)
{
    if (satc_cmd((uint16_t)((op << 8) | fd), flags, (uint16_t)(len >> 16), (uint16_t)len, SATC_MPED, SATC_SPINS))
        return SATC_TIMEOUT;
    return status(out);
}

int satc_buf_write(const void *p, uint32_t len)
{
    const uint8_t *s = p;
    uint32_t w, n = (len + 3u) / 4u;
    if (satc_cmd(0x9100, 0, 0, (uint16_t)len, SATC_EHST, SATC_SPINS) || SATC_CR(0) || wait_bits(SATC_DRDY, SATC_SPINS))
        return SATC_TIMEOUT;
    for (uint32_t i = 0; i < n; i++) {
        w = 0;
        for (uint32_t k = 0; k < 4; k++) w = (w << 8) | (i * 4u + k < len ? s[i * 4u + k] : 0);
        DATA = w;
    }
    DATA = 0; DATA = 0;
    return 0;
}

int satc_buf_read(void *out, uint32_t len)
{
    uint32_t *p = out;
    if (satc_cmd(0x9200, 0, 0, (uint16_t)len, SATC_EHST, SATC_SPINS) || SATC_CR(0) || wait_bits(SATC_DRDY, SATC_SPINS))
        return SATC_TIMEOUT;
    for (uint32_t n = (len + 3u) / 4u; n; n--) *p++ = DATA;
    return 0;
}

int satc_str_call(uint8_t op, const char *s, uint16_t flags, uint32_t *out)
{
    int len = (int)strlen(s);
    if (satc_buf_write(s, (uint32_t)len)) return SATC_TIMEOUT;
    return satc_call(op, 0, flags, (uint32_t)len, out);
}

int satc_api(void)
{
    if (satc_cmd(0xE000, 0x0000, 0x00C1, 0x05E7, SATC_EFLS, SATC_SPINS)) { satc_cd_mode(); return 0; }
    if (satc_cmd(0x0100, 0, 0, 0, 0, SATC_SPINS) || (SATC_CR(2) & 0xFF) != 2) { satc_cd_mode(); return 0; }
    return 1;
}

void satc_vblank(void)
{
    uint32_t i;
    for (i = 0; i < 1000000u && (TVSTAT & 8); i++) {}
    for (i = 0; i < 1000000u && !(TVSTAT & 8); i++) {}
}
