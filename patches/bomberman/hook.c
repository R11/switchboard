/* Saturn Bomberman (USA) MK-81070 V1.003: stand-in pads for slots 2-8 of the offline multitap read. */

typedef struct {
    unsigned char id, size;
    unsigned short data;            /* active low, as SBL delivers it */
} per_rec;

typedef int (*getper_fn)(per_rec **recs, unsigned char **ports);
#define SBL_GETPER ((getper_fn)0x06098EA4)

#define PAD_RIGHT 0x8000
#define PAD_LEFT  0x4000
#define PAD_DOWN  0x2000
#define PAD_UP    0x1000
#define PAD_C     0x0200

#define PLAYERS 8

static per_rec recs[12];
static unsigned char ports[4];
static unsigned long frame;

static unsigned short bot(int i, unsigned long f)
{
    static const unsigned short dirs[4] = { PAD_RIGHT, PAD_DOWN, PAD_LEFT, PAD_UP };
    unsigned short b = dirs[((f >> 6) + (unsigned long)i) & 3];
    if (((f + (unsigned long)i * 16) & 127) < 4)
        b |= PAD_C;
    return b;
}

/* Called in place of SBL's per-get from the game's vblank pad read (0x06007454). */
int hook_getper(per_rec **r, unsigned char **p)
{
    int ret = SBL_GETPER(r, p);
    int i;

    if (!*r)
        return ret;
    frame++;
    recs[0].id = (*r)[0].id;
    recs[0].size = (*r)[0].size;
    recs[0].data = (*r)[0].data;
    for (i = 1; i < 12; i++) {
        recs[i].id = 0x00;
        recs[i].size = i < PLAYERS ? 2 : 0;
        recs[i].data = i < PLAYERS ? (unsigned short)~bot(i, frame) : 0;
    }
    /* A six-player tap on each port: 6 pads on port 1, the rest on port 2. */
    ports[0] = 0x10;
    ports[1] = 6;
    ports[2] = 0x10;
    ports[3] = PLAYERS - 6;
    *r = recs;
    *p = ports;
    return ret;
}
