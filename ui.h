/* ui.h - lowers saturn-app's lobby_scene_t onto VDP2 NBG0 (8x8 cells, 40x28) through saturn-vdp2,
 * with an SGL-free PAL: the switchboard must leave no interrupt handler behind for the game. */

#ifndef UI_H
#define UI_H

#include <saturn_app/scene.h>

#define UI_COLS 40
#define UI_ROWS 28

/* Palette banks: 0-3 are saturn-app's roles (default, highlight, dim, accent); 4-5 are ours. */
enum { UI_WHITE = 0, UI_YELLOW = 1, UI_DIM = 2, UI_CYAN = 3, UI_GREEN = 4, UI_RED = 5 };

#define UI_BG 0x9021u     /* saturn-app's lobby backdrop, rgb555(8, 8, 32) */

void ui_init(void);
void ui_lower(const lobby_scene_t* s);

#endif
