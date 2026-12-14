/* satlaunch.h - a running disc boots another image from the Satiator's SD card (notes/satiator-launch.md). */
#ifndef SATLAUNCH_H
#define SATLAUNCH_H
#include <stdint.h>

#define SAT_DIR_MAX 80

/* A Satiator answers the knock; the CD block is left in CD-ROM mode either way. Bounded. */
int sat_present(void);

/* The /AetherOnlineGames (or /online) folder holding the image whose switchboard payload has match id `game`; 1 found, 0 not, <0 SD error.
 * own: also the folder of `own_game` (this disc), "" when not found. */
int sat_find(uint32_t game, char dir[SAT_DIR_MAX], uint32_t own_game, char own[SAT_DIR_MAX]);

/* Mounts dir/out.desc and boots it. Returns only if it could not (a negative step); the drive may then hold the
 * other image or none, so call sat_mount(own) to put this disc back. */
int sat_launch(const char* dir);

/* Mounts dir/out.desc and waits for the emulated lid; 0 ok. */
int sat_mount(const char* dir);

/* satboot.c, run from low work RAM: the region-free BIOS boot of the disc now in the drive (area: the SMPC area code).
 * Never returns on success. */
int sat_boot(uint32_t area);

#endif
