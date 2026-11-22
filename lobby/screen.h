/* screen.h - the panel drawn as VDP1 sprites, as the Satiator menu's own-libs build draws it. */

#ifndef LOBBY_SCREEN_H
#define LOBBY_SCREEN_H

#include "panel.h"

void screen_init(void);          /* resets VDP1 and VDP2 to 320x224, uploads the fonts, display on */
extern const panel_draw_t screen_ops;
void screen_off(void);           /* VDP1 stops drawing and sprites are hidden: before a game, or VDP2 text */

#endif
