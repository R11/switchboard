/* bupraw.h - one named save from the internal backup RAM, read straight from its blocks (never written).
 * Pure apart from the reader it is given, so the host tests build it too. */

#ifndef BUPRAW_H
#define BUPRAW_H

#include <stdint.h>

#define BUPRAW_DIR 36                /* SBL BupDir: name 12, comment 11, language, date, datasize, blocksize, pad */

/* rd(i): logical byte i of the device (64-byte blocks; the internal RAM keeps them on odd addresses).
 * Writes the save's BupDir then its data to out; returns their length, 0 when there is no such save, -1 when it
 * is broken or longer than max. */
int bupraw_find(uint8_t (*rd)(uint32_t i), const char* name, uint8_t* out, int max);

/* The save this console offers a session: its own (n from bupraw_find), else the disc's default (BupDir and data,
 * deflen bytes), copied to save. Returns the length, 0 for none. */
int bupraw_share(uint8_t* save, int n, int max, const uint8_t* def, int deflen);

/* The internal backup RAM at 0x00180000. */
uint8_t bupraw_internal(uint32_t i);

#endif
