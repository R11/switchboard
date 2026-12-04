/* satcmd.h - libsatiator's CD block commands (public domain, James Laird-Wah) with every wait bounded: without a
 * Satiator its unbounded waits spin forever with interrupts masked. */
#ifndef SATCMD_H
#define SATCMD_H
#include <stdint.h>

#define SATC_HIRQ  (*(volatile uint16_t *)0x25890008u)
#define SATC_CR(n) (*(volatile uint16_t *)(0x25890018u + 4u * (n)))
#define SATC_CMOK  0x0001
#define SATC_DRDY  0x0002
#define SATC_ESEL  0x0040
#define SATC_EHST  0x0080
#define SATC_EFLS  0x0200
#define SATC_MPED  0x0800
#define SATC_SPINS 3000000u
#define SATC_TIMEOUT (-100)

/* 0, or -1 when the CD block never took it (no CMOK) or never raised `wait`. */
int satc_cmd(uint16_t a, uint16_t b, uint16_t c, uint16_t d, uint16_t wait, uint32_t spins);

/* API mode: 1 when a Satiator answered, else 0 with the CD block back in CD-ROM mode. From a running disc only E000
 * knocks; 9300 is answered in API mode alone (real hardware), so it is the way out, never the way in. */
int satc_api(void);
void satc_cd_mode(void);

/* A call's result: 0 ok, -FRESULT, or SATC_TIMEOUT; *out gets its length word. */
int satc_call(uint8_t op, uint8_t fd, uint16_t flags, uint32_t len, uint32_t *out);
int satc_str_call(uint8_t op, const char *s, uint16_t flags, uint32_t *out);
int satc_buf_read(void *out, uint32_t len);
/* Bytes to the Satiator's buffer (at most 2048) for the next call; 0 or SATC_TIMEOUT. */
int satc_buf_write(const void *p, uint32_t len);

/* Waits for the next V-blank-in edge (bounded). */
void satc_vblank(void);

#endif
