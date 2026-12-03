/* ker_cdda_vbls[n]: CD-DA track n's play length in 60 Hz VBLs (sectors * 4 / 5, INDEX 01 to the end of its file),
 * from K10a's cue; 0: not an audio track. */
#ifndef KER_CDDA_H
#define KER_CDDA_H
#define KER_CDDA_NTRACKS 100
static const kl_u16 ker_cdda_vbls[KER_CDDA_NTRACKS] = {
        0,     0,   300,   540,  7947,  8589,  7965,  9068,
     8108,  9415,  8512,  8609,  8175,   257,   240,   240,
      240,   240,   240,   240,   240,   240,   240,   240,
      262,   240,   240,   240,   240,   240,   240,   240,
      240,   240,   240,   240,   240,   240,   240,   240,
      240,   240,   240,   240,   240,   291,   240,   240,
      240,   240,   240,   240,   240,   240,   363,   372,
      240,   240,   240,   240,   240,   240,   240,   240,
      240,   240,   240,   240,   240,   260,   240,   240,
      240,   240,   240,   289,   240,     0,     0,     0,
        0,     0,     0,     0,     0,     0,     0,     0,
        0,     0,     0,     0,     0,     0,     0,     0,
        0,     0,     0,     0,
};
#endif
