/* ui.c - the switchboard's shell for saturn-vdp2: NBG0 cell mode set up by register, no SGL. */

#include <stdint.h>
#include <string.h>

#include <saturn_base/font_8x8.h>
#include <saturn_vdp2.h>
#include <saturn_vdp2/pal.h>

#include "ui.h"

#define VDP2_REG(off) (*(volatile uint16_t*)(0x25F80000u + (off)))
#define VRAM16        ((volatile uint16_t*)0x25E00000u)
#define CRAM16        ((volatile uint16_t*)0x25F00000u)

#define CHAR_OFF 0x0000u    /* font: 95 cells x 32 bytes */
#define PNT_OFF  0x4000u    /* one 64x64 page of 1-word names */
#define BACK_OFF 0x6000u    /* back screen colour word */

#define RGB(r, g, b) ((uint16_t)(0x8000u | ((b) << 10) | ((g) << 5) | (r)))

static uint16_t s_shadow[UI_ROWS * UI_COLS], s_frame[UI_ROWS * UI_COLS];

static saturn_result_t pal_init(void* ctx)
{
    static const uint16_t fg[6] = { RGB(28, 30, 31), RGB(31, 28, 12), RGB(14, 16, 20), RGB(12, 28, 31),
                                    RGB(8, 28, 10), RGB(31, 10, 8) };
    (void)ctx;
    for (uint32_t off = 0; off < 0x120; off += 2) VDP2_REG(off) = 0;
    for (uint32_t i = 0; i < 0x7000u / 2; i++) VRAM16[i] = 0;
    for (int i = 0; i < 6 * 16; i++) CRAM16[i] = 0;
    for (int b = 0; b < 6; b++) CRAM16[b * 16 + 15] = fg[b];
    saturn_font_to_4bpp(15, (uint8_t*)(0x25E00000u + CHAR_OFF));
    VRAM16[BACK_OFF / 2] = UI_BG;
    memset(s_shadow, 0, sizeof(s_shadow));

    VDP2_REG(0x10) = 0x0044;   /* CYCA0: T0-T1 NBG0 names, T2-T3 NBG0 characters */
    VDP2_REG(0x12) = 0xFFFF;
    VDP2_REG(0x14) = 0xFFFF;
    VDP2_REG(0x16) = 0xFFFF;
    VDP2_REG(0x18) = 0xFFFF;
    VDP2_REG(0x1A) = 0xFFFF;
    VDP2_REG(0x1C) = 0xFFFF;
    VDP2_REG(0x1E) = 0xFFFF;
    VDP2_REG(0x28) = 0x0000;   /* CHCTLA: NBG0 16 colours, cells, 1x1 */
    VDP2_REG(0x30) = 0x8000;   /* PNCN0: 1-word names, 10-bit character numbers */
    VDP2_REG(0x40) = (uint16_t)((PNT_OFF / 0x2000u) << 8 | (PNT_OFF / 0x2000u));
    VDP2_REG(0x42) = VDP2_REG(0x40);
    VDP2_REG(0x78) = 0x0001;   /* zoom 1.0 */
    VDP2_REG(0x7C) = 0x0001;
    VDP2_REG(0xAC) = 0x0000;   /* back screen: one colour at BACK_OFF */
    VDP2_REG(0xAE) = (uint16_t)(BACK_OFF / 2);
    VDP2_REG(0xF8) = 0x0007;   /* NBG0 priority */
    VDP2_REG(0x20) = 0x0001;   /* BGON: NBG0 */
    VDP2_REG(0x00) = 0x8000;   /* display on, 320x224 */
    return SATURN_OK;
}

static void pal_shutdown(void* ctx) { (void)ctx; }

static saturn_result_t pal_flush(void* ctx, uint16_t bg, const saturn_vdp2_text_t* t, uint16_t n)
{
    (void)ctx;
    VRAM16[BACK_OFF / 2] = bg;
    memset(s_frame, 0, sizeof(s_frame));
    for (uint16_t i = 0; i < n; i++) {
        uint16_t pos = (uint16_t)(t[i].row * UI_COLS + t[i].col);
        for (uint8_t c = 0; c < t[i].len && t[i].col + c < UI_COLS; c++) {
            int idx = (unsigned char)t[i].text[c] - SATURN_FONT_FIRST_CHAR;
            if (idx <= 0 || idx >= SATURN_FONT_CHAR_COUNT) continue;
            s_frame[pos + c] = (uint16_t)((t[i].palette & 0xF) << 12 | idx);
        }
    }
    for (int r = 0; r < UI_ROWS; r++)
        for (int c = 0; c < UI_COLS; c++) {
            int k = r * UI_COLS + c;
            if (s_frame[k] != s_shadow[k]) {
                VRAM16[PNT_OFF / 2 + r * 64 + c] = s_frame[k];
                s_shadow[k] = s_frame[k];
            }
        }
    return SATURN_OK;
}

static const saturn_vdp2_pal_t k_pal = { pal_init, pal_shutdown, pal_flush, 0 };

void ui_init(void)
{
    saturn_vdp2_install_pal(&k_pal);
    (void)saturn_vdp2_init();
}

void ui_lower(const lobby_scene_t* s)
{
    if (saturn_vdp2_begin_frame() != SATURN_OK) return;
    (void)saturn_vdp2_clear(s->bg_color);
    for (uint16_t i = 0; i < s->n_texts; i++)
        (void)saturn_vdp2_print(s->texts[i].col, s->texts[i].row, s->texts[i].palette, s->texts[i].str);
    (void)saturn_vdp2_end_frame();
}
