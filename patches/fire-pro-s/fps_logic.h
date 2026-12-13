/* fps_logic.h -- Fire Pro Wrestling S's hook logic with no Saturn address in it: hook.c uses it, host_test.c tests it.
 *
 * The game's SBL per-get (1ST.BIN 0x0602DB24) hands back a ports array (type, connectors per port; type 0x10 is the
 * six-player tap) and records of 11 bytes (kind, size, 9 data bytes) for port 1's connectors then port 2's; a port with
 * no connector still takes one record's room (1ST 0x0600564E). A connector whose kind|size is 0xFF is empty
 * (0x06005884, 0x06005984). A pad's buttons are data bytes 0-1, active low, SMPC order R L D U St A C B | R X Y Z L
 * (0x06005ADC). This is the lockstep wire's pad (LS_PADW 2, LS_LEAVE 0x0F00 = St A C B). */
#ifndef FPS_LOGIC_H
#define FPS_LOGIC_H

typedef unsigned char fps_u8;
typedef unsigned short fps_u16;
typedef unsigned long fps_u32;

#define FPS_SEATS    6
#define FPS_REC      11
#define FPS_NREC     (FPS_SEATS + 1)        /* six tap connectors, then port 2's (no connector) record room */
#define FPS_TAP      0x10u
#define FPS_DIRECT   0xF0u
#define FPS_BUTTONS  0xFFF8u
#define FPS_SYNC     0xFFFFu                /* lsnet's LS_PAD_SYNC / LS_PAD_ABSENT at LS_PADW 2 */
#define FPS_ABSENT   0xFFFEu

/* A record that reads as a pad: a digital pad (0x02) or a 3D pad (0x16), both with the buttons first. */
static int fps_is_pad(const fps_u8 *r)
{
    fps_u8 k = (fps_u8)(r[0] | r[1]);

    return k == 0x02u || k == 0x16u;
}

/* This console's pad from SBL's real output: the first pad on port 1's connectors, else port 2's; active high. */
static fps_u16 fps_local(const fps_u8 *ports, const fps_u8 *recs)
{
    const fps_u8 *r = recs;
    int p, c, n;

    for (p = 0; p < 2; p++) {
        n = ports[2 * p + 1];
        for (c = 0; c < n; c++)
            if (fps_is_pad(r + c * FPS_REC))
                return (fps_u16)(~(r[c * FPS_REC + 2] << 8 | r[c * FPS_REC + 3]) & FPS_BUTTONS);
        r += (n ? n : 1) * FPS_REC;
    }
    return 0;
}

/* The seats with no pad for the session: those past the room's, and those whose run-0 pad is the helper's absent
   mark; after run 0 the mask stays as it was. */
static fps_u16 fps_absent(fps_u16 absent, fps_u32 run, int seats, const fps_u16 *row)
{
    int i;

    if (run)
        return absent;
    absent = 0;
    for (i = 0; i < FPS_SEATS; i++)
        if (i >= seats || row[i] == FPS_ABSENT)
            absent |= (fps_u16)(1u << i);
    return absent;
}

/* The per-get's answer in a session: port 1 a six-player tap, connector k seat k's pad (a sync mark: no buttons),
   absent seats empty connectors; port 2 nothing. */
static void fps_fill(fps_u8 *ports, fps_u8 *recs, fps_u16 absent, const fps_u16 *row)
{
    int i, j;
    fps_u16 b;
    fps_u8 *r;

    ports[0] = FPS_TAP;
    ports[1] = FPS_SEATS;
    ports[2] = FPS_DIRECT;
    ports[3] = 0;
    for (i = 0; i < FPS_NREC; i++) {
        r = recs + i * FPS_REC;
        for (j = 0; j < FPS_REC; j++)
            r[j] = 0;
        if (i >= FPS_SEATS || (absent >> i & 1u)) {
            r[0] = 0xF0;
            r[1] = 0x0F;
            continue;
        }
        b = row[i] == FPS_SYNC || row[i] == FPS_ABSENT ? 0 : (fps_u16)(row[i] & FPS_BUTTONS);
        r[1] = 0x02;
        r[2] = (fps_u8)~(b >> 8);
        r[3] = (fps_u8)~b;
    }
}

/* The session seed into the game's random state: frame counter, 2ND's reseed word, the C library's rand state. */
static void fps_seed(fps_u32 seed, fps_u32 *frames, fps_u32 *reseed, fps_u32 *rand_state)
{
    *frames = seed >> 16;
    *reseed = seed;
    *rand_state = seed;
}

#endif
