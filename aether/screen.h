/* screen.h - the panel drawn as VDP1 sprites, as the Satiator menu's own-libs build draws it (Aether's look). */

#ifndef LOBBY_SCREEN_H
#define LOBBY_SCREEN_H

#include "panel.h"

void screen_init(void);          /* resets VDP1 and VDP2 to 320x224, uploads the fonts and art, display on */
extern const panel_draw_t screen_ops;
void screen_off(void);           /* an empty list from the next field (both buffers erased), sprites hidden, no
                                  * colour offset: before a game, or VDP2 text */
/* The program calls screen_vblank() once a field (its frame clock) from now on: the status card fades in and out and
 * its dots pulse. game: this disc's title, shown on the card while it joins (NULL: none). Without this call the card
 * is drawn at once at full brightness and stands still. */
void screen_live(const char* game);
void screen_vblank(void);
void screen_fade_out(void);      /* the card fades to black over the next 12 fields (the game is about to boot) */

#endif
