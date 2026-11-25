/* satret.h - leave a running image for the Satiator menu, as libsatiator's s_reset_to_satiator does. */
#ifndef SATRET_H
#define SATRET_H

/* Returns only if it could not: no Satiator answered (the CD block is back in CD-ROM mode), or its menu did not load. */
int satiator_return(void);

#endif
