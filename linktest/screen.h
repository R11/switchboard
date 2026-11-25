/* screen.h - a 40x28 text grid on VDP2 NBG0, written cell by cell (no SGL, no VDP1, no waits). */

#ifndef LT_SCREEN_H
#define LT_SCREEN_H

#define SCR_COLS 40
#define SCR_ROWS 28

enum { C_WHITE = 0, C_YELLOW = 1, C_DIM = 2, C_CYAN = 3, C_GREEN = 4, C_RED = 5 };

void scr_init(void);
/* The row from col on, padded with spaces to the end of the row; only changed cells reach VRAM. */
void scr_row(int row, int col, int colour, const char* s);

#endif
