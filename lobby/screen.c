/* screen.c - the panel's screen on VDP1: saturn-libs glyph-sprite text and the Satiator menu's window box.
 * VDP2 shows only the back screen. No SGL and no interrupts. */

#include <string.h>

#include <saturn_base/fonts.h>
#include <saturn_vdp1.h>
#include <saturn_vdp1/regs.h>
#include <saturn_vdp1/text.h>

#include "screen.h"

#define R16(a)        (*(volatile uint16_t*)(a))
#define VDP1_VRAM     0x25C00000u
#define VDP1_TVMR     R16(0x25D00000u)
#define VDP1_FBCR     R16(0x25D00002u)
#define VDP1_PTMR     R16(0x25D00004u)
#define VDP1_EWDR     R16(0x25D00006u)
#define VDP1_EWLR     R16(0x25D00008u)
#define VDP1_EWRR     R16(0x25D0000Au)
#define VDP2_VRAM     0x25E00000u
#define VDP2_CRAM     0x25F00000u
#define VDP2_REG(off) R16(0x25F80000u + (off))

#define RGB(r, g, b)  ((uint16_t)(0x8000u | ((b) << 10) | ((g) << 5) | (r)))

static struct { int x, y, w, h; } s_box;
static struct { int16_t x, y; uint16_t colour; char s[40]; } s_text[12];
static int s_ntext;
static panel_row_t s_rows[PANEL_LIST_ROWS];
static int s_nrows, s_list_x, s_list_y, s_cursor;

/* The iapetus font8x8 glyph 0x10: the Satiator menu's list cursor. */
static const uint8_t k_cursor_bits[8] = { 0x80, 0xE0, 0xF8, 0xFE, 0xF8, 0xE0, 0x80, 0x00 };
static const saturn_font_desc_t k_cursor_font = { "cursor", k_cursor_bits, 8, 8, 8, 0x10, 1, 1 };
static int s_cursor_font;
static saturn_font_desc_t s_font;     /* Spleen 5x8 in 6-pixel steps: its 1-pixel strokes want the air on a TV */

static uint16_t colour(int c)
{
    return c == PANEL_CAPTION ? RGB(31, 31, 31) : c == PANEL_GREY ? RGB(13, 13, 13) : RGB(0, 0, 0);
}

static void reset_vdp(void)
{
    volatile uint16_t* p;
    uint32_t i;
    for (i = 0; i < 0x200; i += 2) VDP2_REG(i) = 0;     /* also TVMD: display off */
    VDP1_PTMR = 0;
    for (p = (volatile uint16_t*)VDP1_VRAM, i = 0; i < 0x40000; i++) p[i] = 0;
    *(volatile uint16_t*)VDP1_VRAM = 0x8000;            /* draw end */
    VDP1_TVMR = 0;                                       /* 16 bpp */
    VDP1_FBCR = 0;                                       /* erase and change every field */
    VDP1_EWDR = 0;
    VDP1_EWLR = 0;
    VDP1_EWRR = (320 / 8) << 9 | 223;
    VDP2_REG(0xE0) = 0x0020;                             /* SPCTL: sprite pixels palette or RGB by MSB */
    VDP1_PTMR = 2;                                       /* draw the list at every frame change */
    for (p = (volatile uint16_t*)VDP2_VRAM, i = 0; i < 0x40000; i++) p[i] = 0;
    for (p = (volatile uint16_t*)VDP2_CRAM, i = 0; i < 0x800; i++) p[i] = 0;
    VDP2_REG(0xAC) = 0x0003;                             /* back screen: the last VRAM word, black */
    VDP2_REG(0xAE) = 0xFFFF;
    for (i = 0x010; i <= 0x01E; i += 2) VDP2_REG(i) = 0xFFFF;   /* VRAM cycle patterns: no access */
    VDP2_REG(0x010) = 0x15EE;
    VDP2_REG(0x012) = 0x44EE;
    VDP2_REG(0x020) = 0;                                 /* BGON: no backgrounds */
    for (i = 0xF0; i <= 0xF6; i += 2) VDP2_REG(i) = 0x0101;     /* sprite priorities */
}

void screen_init(void)
{
    reset_vdp();
    saturn_vdp1_register_regs_pal();
    saturn_vdp1_init(320, 224);
    saturn_vdp1_text_reset();
    s_font = saturn_font_spleen_5x8;
    s_font.advance_x = 6;
    saturn_vdp1_font_add(&s_font);
    s_cursor_font = saturn_vdp1_font_add(&k_cursor_font);
    saturn_vdp1_begin_frame();
    saturn_vdp1_end_frame();
    VDP2_REG(0x000) = 0x8000;                            /* TVMD: display on, 320x224 */
}

void screen_off(void)
{
    VDP1_PTMR = 0;
    *(volatile uint16_t*)VDP1_VRAM = 0x8000;
    for (uint32_t i = 0xF0; i <= 0xF6; i += 2) VDP2_REG(i) = 0;
}

static void d_begin(void* u)
{
    (void)u;
    s_box.w = 0;
    s_ntext = s_nrows = 0;
    s_cursor = -1;
}

static void d_window(void* u, int x, int y, int w, int h)
{
    (void)u;
    s_box.x = x; s_box.y = y; s_box.w = w; s_box.h = h;
}

static void d_text(void* u, int x, int y, int c, const char* s)
{
    (void)u;
    if (s_ntext == (int)(sizeof(s_text) / sizeof(s_text[0]))) return;
    s_text[s_ntext].x = (int16_t)x;
    s_text[s_ntext].y = (int16_t)y;
    s_text[s_ntext].colour = colour(c);
    strncpy(s_text[s_ntext].s, s, sizeof(s_text[0].s) - 1);
    s_text[s_ntext].s[sizeof(s_text[0].s) - 1] = '\0';
    s_ntext++;
}

static void d_list(void* u, int x, int y, const panel_row_t* rows, int n, int cursor)
{
    (void)u;
    if (n > PANEL_LIST_ROWS) n = PANEL_LIST_ROWS;
    memcpy(s_rows, rows, sizeof(*rows) * (size_t)n);
    s_nrows = n;
    s_list_x = x;
    s_list_y = y;
    s_cursor = cursor;
}

/* The command list is redrawn by VDP1 every field; it is rewritten only when the screen changes. */
static void d_end(void* u)
{
    const uint16_t fill = RGB(26, 26, 25), light = RGB(31, 31, 31), dark = RGB(10, 10, 10), bar = RGB(2, 5, 14);
    (void)u;
    saturn_vdp1_begin_frame();
    if (s_box.w) {
        int x = s_box.x, y = s_box.y, w = s_box.w, h = s_box.h;
        saturn_vdp1_submit_quad((int16_t)x, (int16_t)y, (uint16_t)w, (uint16_t)h, fill);
        saturn_vdp1_submit_quad((int16_t)x, (int16_t)y, (uint16_t)w, 1, light);
        saturn_vdp1_submit_quad((int16_t)x, (int16_t)y, 1, (uint16_t)h, light);
        saturn_vdp1_submit_quad((int16_t)x, (int16_t)(y + h - 1), (uint16_t)w, 1, dark);
        saturn_vdp1_submit_quad((int16_t)(x + w - 1), (int16_t)y, 1, (uint16_t)h, dark);
        saturn_vdp1_submit_quad((int16_t)(x + 2), (int16_t)(y + 2), (uint16_t)(w - 4), 12, bar);
    }
    for (int i = 0; i < s_ntext; i++) saturn_vdp1_draw_text(s_text[i].x, s_text[i].y, s_text[i].s, s_text[i].colour);
    for (int r = 0; r < s_nrows; r++) {
        int16_t y = (int16_t)(s_list_y + 8 * r);
        saturn_vdp1_draw_text((int16_t)s_list_x, y, s_rows[r].text, colour(s_rows[r].grey ? PANEL_GREY : PANEL_INK));
        if (r == s_cursor) {
            saturn_vdp1_font_select(s_cursor_font);
            saturn_vdp1_draw_text((int16_t)(s_list_x - 16), y, "\x10", RGB(0, 0, 0));
            saturn_vdp1_font_select(0);
        }
    }
    saturn_vdp1_end_frame();
}

const panel_draw_t screen_ops = { 0, d_begin, d_window, d_text, d_list, d_end };
