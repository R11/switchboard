/* satret.h - leave a running image for the Satiator's own menu, as Aether's in-game reset does (SMPC SYSRES). */
#ifndef SATRET_H
#define SATRET_H

/* Returns only if it could not: -1 no Satiator answered (the CD block is back in CD-ROM mode), else the reset failed. */
int satiator_return(void);

#endif
