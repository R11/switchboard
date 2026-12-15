/* screen.c - the panel's screen on VDP1: no SGL and no interrupts. Aether's variant.
 * Copyright (c) 2026 Farkus, BSD-3-Clause, docs/licences.md (Aether's notice).
 *
 * Two looks. The status card (the panel's busy and message screens, and panel_start_only's wait line): the menu's Saturn gradient
 * one colour per line on the VDP2 back screen, the Aether mark with AETHER over ONLINE, and a card with the game, the
 * step and a three-dot pulse, in the menu's anti-aliased Noto type (aether_mark.c, mkmark.py): every glyph a 4 bpp
 * VDP1 sprite through a lookup table that runs from the colour under it to the ink. Every line is measured and fitted
 * to the card (shortened with an ellipsis, a message wrapped), centred, inside the TV's safe area. The lists (the
 * lobby) keep R11's 8x8 window, moved inside the safe area; our room is drawn in the menu's type (end_room).
 *
 * Fades and the pulse need a call every field: main.c calls screen_vblank() from its frame clock once screen_live()
 * said so; without it the card is drawn at full brightness and stands still. screen_off() leaves both frame buffers
 * empty (blank_list): a game whose loader shows the sprite layer before drawing (Three Dirty Dwarves) no longer shows
 * the last panel over its load. */

#include <string.h>

#include <saturn_base/fonts.h>
#include <saturn_vdp1.h>
#include <saturn_vdp1/hw.h>
#include <saturn_vdp1/regs.h>
#include <saturn_vdp1/text.h>

#include "aether_mark.h"
#include "screen.h"

#define R16(a)        (*(volatile uint16_t*)(a))
#define VDP1_VRAM     0x25C00000u
#define VDP1_TVMR     R16(0x25D00000u)
#define VDP1_FBCR     R16(0x25D00002u)
#define VDP1_PTMR     R16(0x25D00004u)
#define VDP1_EWDR     R16(0x25D00006u)
#define VDP1_EWLR     R16(0x25D00008u)
#define VDP1_EWRR     R16(0x25D0000Au)
#define VDP1_EDSR     R16(0x25D00010u)
#define VDP2_VRAM     0x25E00000u
#define VDP2_CRAM     0x25F00000u
#define VDP2_REG(off) R16(0x25F80000u + (off))

/* The menu's Saturn theme (Aether's menu/src/theme.c): text, highlight, accent, panel (55 % over the gradient), dim text. */
#define C_TXT   0xE8EEF8u
#define C_HI    0x78C8FFu
#define C_ACC   0x409CFFu
#define C_PANEL 0x080C1Au
#define C_DIM   0x8C98AFu
#define C_LIT   0xC9D3EAu
#define C_GRN   0x45D483u                           /* the room's state dots and ping bars (Aether's ondraw.c) */
#define C_AMB   0xF5B942u
#define C_RED   0xFF7A6Bu
#define C_GOLD  0xF5C542u
#define PANEL_A 140u                                /* /256: the theme's 55 % */

/* VDP2 VRAM: the back screen's line colours (ST-058-R2 7.x, BKCLMD per line), above everything ui.c uses. */
#define BACK_TAB  0x7FC00u
/* VDP1 VRAM: lookup tables for the card (the library's own, 0x10000, serve the list screens) */
#define LUT_BASE  0x7E000u
#define LUT_MAX   64u
#define CMD_MAX   1000u
/* the palette-coded pulse dots: VDP1 writes these codes, VDP2 colours them from CRAM (SPCTL 0x20: type 0, MSB 0 =
 * palette, ST-058-R2 9.1), so the pulse is three CRAM writes a field and never touches the command list */
#define DOT_CODE  0x0010u
#define FADE_IN   10u                               /* fields: short, so a stall right after (no frame clock) stays lit */
#define FADE_HOLD 6u                                /* fields "Starting..." stands lit before it fades */
#define FADE_OUT  12u

#define SAFE_X0 16
#define SAFE_X1 304
#define CARD_W  256
#define CARD_X  ((320 - CARD_W) / 2)
#define CARD_PAD 14
#define CREDIT  "switchboard by R11"


static struct { int x, y, w, h; } s_box;
static struct { int16_t x, y; uint16_t colour; char s[40]; } s_text[12];
static int s_ntext;
static panel_row_t s_rows[PANEL_LIST_ROWS];
static int s_nrows, s_list_x, s_list_y, s_cursor;
static panel_card_t s_card;
static char s_card_buf[4][104];
static int s_has_card;
static char s_room_game[40], s_room_line[PANEL_ROW_W + 1];
static int s_is_room;

/* The iapetus font8x8 glyph 0x10: the Satiator menu's list cursor. */
static const uint8_t k_cursor_bits[8] = { 0x80, 0xE0, 0xF8, 0xFE, 0xF8, 0xE0, 0x80, 0x00 };
static const saturn_font_desc_t k_cursor_font = { "cursor", k_cursor_bits, 8, 8, 8, 0x10, 1, 1 };
static int s_cursor_font;

static uint32_t s_tex_img[3], s_tex_face[3];       /* VDP1 VRAM byte addresses */
static uint16_t s_goff[3][AE_GLYPHS];               /* each glyph's place in its face's VRAM, in 8 bytes */
static const ae_img_t* const k_imgs[3] = { &ae_mark, &ae_word, &ae_online };
static const ae_face_t* const k_faces[3] = { &ae_face_title, &ae_face_body, &ae_face_small };
enum { F_TITLE, F_BODY, F_SMALL };

static uint32_t s_slot, s_luts;
static char s_game[40];
static int s_live;                                  /* screen_vblank() is called every field */
static volatile int s_on;                           /* the card is up (screen_vblank animates it) */
static uint32_t s_t, s_fade;                        /* fields; the fade's level 0..256 */
static int s_fade_dir;                              /* +1 in, -1 out, 0 still */
static uint32_t s_hold;                             /* fields left before a fade-out starts */
static uint32_t s_blank;                            /* 0: the list draws; n: emptied, n - 1 frame changes ago */
static uint32_t s_dot_bg, s_dot_y;

/* ---- colour ---- */

static uint32_t mixc(uint32_t a, uint32_t b, uint32_t t)        /* 0xRRGGBB, t / 256 of the way to b */
{
    uint32_t o = 0;
    for (int s = 0; s <= 16; s += 8) {
        int ca = (int)((a >> s) & 255u), cb = (int)((b >> s) & 255u);
        o |= (uint32_t)(ca + ((cb - ca) * (int)t) / 256) << s;
    }
    return o;
}

static uint16_t c555(uint32_t x) { return (uint16_t)(0x8000u | ((x & 0xF8u) << 7) | ((x >> 6) & 0x3E0u) | ((x >> 19) & 31u)); }

static uint32_t grad(int y) { return mixc(AE_GRAD_TOP, AE_GRAD_BOT, (uint32_t)(y < 0 ? 0 : y > 223 ? 223 : y) * 256u / 223u); }
static uint32_t card_at(int y) { return mixc(grad(y), C_PANEL, PANEL_A); }

/* ---- VDP1 ---- */

/* (Aether) VDP1 and VDP2 VRAM are not cleared (R11's reset cleared both, 512 KB each, ~12 fields of black at every
 * boot, measured on the rig): VDP1 reads only the list, the tables and the art written here, and with BGON 0 VDP2 reads
 * only the back screen's line table. */
static void reset_vdp(void)
{
    volatile uint16_t* p;
    uint32_t i;
    for (i = 0; i < 0x200; i += 2) VDP2_REG(i) = 0;     /* also TVMD: display off */
    VDP1_PTMR = 0;
    *(volatile uint16_t*)VDP1_VRAM = 0x8000;            /* draw end */
    VDP1_TVMR = 0;                                       /* 16 bpp */
    VDP1_FBCR = 0;                                       /* erase and change every field */
    VDP1_EWDR = 0;
    VDP1_EWLR = 0;
    VDP1_EWRR = (320 / 8) << 9 | 223;
    VDP2_REG(0xE0) = 0x0020;                             /* SPCTL: sprite pixels palette or RGB by MSB, type 0 */
    VDP1_PTMR = 2;                                       /* draw the list at every frame change */
    for (p = (volatile uint16_t*)VDP2_CRAM, i = 0; i < 0x800; i++) p[i] = 0;
    for (i = 0; i < 224; i++)                            /* the back screen: the theme's gradient, a colour a line */
        *(volatile uint16_t*)(VDP2_VRAM + BACK_TAB + 2u * i) = c555(grad((int)i));
    VDP2_REG(0xAC) = (uint16_t)(0x8000u | (BACK_TAB >> 17));
    VDP2_REG(0xAE) = (uint16_t)(BACK_TAB >> 1);
    for (i = 0x010; i <= 0x01E; i += 2) VDP2_REG(i) = 0xFFFF;   /* VRAM cycle patterns: no access */
    VDP2_REG(0x010) = 0x15EE;
    VDP2_REG(0x012) = 0x44EE;
    VDP2_REG(0x020) = 0;                                 /* BGON: no backgrounds */
    for (i = 0xF0; i <= 0xF6; i += 2) VDP2_REG(i) = 0x0101;     /* sprite priorities */
}

/* The colour offset (ST-058-R2 13): sprites and the back screen, level 0 black .. 256 as drawn. */
static void offset(uint32_t level)
{
    int v = level >= 256u ? 0 : -(int)((256u - level) * 255u / 256u);
    VDP2_REG(0x112) = 0;                                 /* CLOFSL: offset A for both */
    VDP2_REG(0x114) = (uint16_t)(v & 0x1FF);
    VDP2_REG(0x116) = (uint16_t)(v & 0x1FF);
    VDP2_REG(0x118) = (uint16_t)(v & 0x1FF);
    VDP2_REG(0x110) = level >= 256u ? 0 : 0x0060;       /* CLOFEN: SPCOEN | BKCOEN */
}

static void upload_assets(void)
{
    uint8_t row[AE_GLYPH_MAX];                       /* one glyph's 8 px rows (on the stack: .bss is tight) */
    uint32_t t = saturn_vdp1_text_tex_end();
    for (int i = 0; i < 3; i++) {
        const ae_img_t* m = k_imgs[i];
        uint32_t n = (uint32_t)m->w * m->h / 2u;
        (void)saturn_vdp1_upload(t, m->bits, n);
        s_tex_img[i] = SATURN_VDP1_HW_OWNED_TEX_ADDR + t;
        t = (t + n + 7u) & ~7u;
    }
    for (int f = 0; f < 3; f++) {                    /* each glyph's nibbles into 8 px rows (aether_mark.h) */
        const ae_face_t* fc = k_faces[f];
        const uint8_t* src = fc->bits;
        s_tex_face[f] = SATURN_VDP1_HW_OWNED_TEX_ADDR + t;
        for (uint32_t g = 0, at = 0; g < AE_GLYPHS; g++) {
            uint32_t w = fc->g[g].w, h = fc->g[g].h, w8 = (w + 7u) & ~7u, n = w8 / 2u * h, k = 0;
            s_goff[f][g] = (uint16_t)(at >> 3);
            if (!w) continue;
            memset(row, 0, n);
            for (uint32_t y = 0; y < h; y++)
                for (uint32_t x = 0; x < w; x++, k++) {
                    uint32_t v = (uint32_t)(src[k >> 1] >> ((k & 1u) ? 0 : 4)) & 15u;
                    row[y * (w8 / 2u) + x / 2u] |= (uint8_t)(x & 1u ? v : v << 4);
                }
            (void)saturn_vdp1_upload(t + at, row, n);
            src += (w * h + 1u) / 2u;
            at += (n + 7u) & ~7u;
        }
        t = (t + fc->vram + 7u) & ~7u;
    }
}

void screen_init(void)
{
    s_on = 0;
    s_blank = 0;
    reset_vdp();
    offset(s_live ? 0 : 256);
    s_fade = s_live ? 0 : 256;
    s_fade_dir = 0;
    saturn_vdp1_register_regs_pal();
    saturn_vdp1_init(320, 224);
    saturn_vdp1_text_reset();
    saturn_vdp1_font_add(&saturn_font_default);
    s_cursor_font = saturn_vdp1_font_add(&k_cursor_font);
    upload_assets();
    saturn_vdp1_begin_frame();
    saturn_vdp1_end_frame();
    VDP2_REG(0x000) = 0x8000;                            /* TVMD: display on, 320x224 */
}

/* The empty list: VDP1 erases a buffer at each frame change and draws nothing into it (FBCR 0, PTMR 2), so two changes
 * later neither frame buffer holds the panel. A game's loader that shows the sprite layer before it draws anything
 * shows those buffers: Three Dirty Dwarves showed the last panel for 222 fields over its load (rig), and the panel's
 * last frame was still there with only the list emptied, so screen_off waits for the two changes; after a finished
 * fade-out they have already happened (screen_vblank counts them). */
static void blank_list(void) { *(volatile uint16_t*)VDP1_VRAM = 0x8000; s_blank = 1; }

void screen_off(void)
{
    s_on = 0;
    if (!s_blank) blank_list();
    while (s_blank < 3u) {                               /* the changes still owed: at most two fields */
        uint32_t n = 0;
        while ((R16(0x25F80004u) & 8u) && ++n < 2000000u) {}
        n = 0;
        while (!(R16(0x25F80004u) & 8u) && ++n < 2000000u) {}
        s_blank++;
    }
    for (uint32_t i = 0xF0; i <= 0xF6; i += 2) VDP2_REG(i) = 0;
    VDP2_REG(0x110) = 0;                                 /* no colour offset left for the game */
    VDP2_REG(0x114) = VDP2_REG(0x116) = VDP2_REG(0x118) = 0;
}

void screen_live(const char* game)
{
    s_live = 1;
    s_game[0] = '\0';
    if (game) { strncpy(s_game, game, sizeof(s_game) - 1); s_game[sizeof(s_game) - 1] = '\0'; }
}

void screen_fade_out(void)
{
    if (!s_live || !s_on) return;
    s_fade_dir = -1;
    s_hold = FADE_HOLD;
}

static void dots(uint32_t t)
{   /* a soft pulse that walks the three dots, 40 fields a round; still (the middle one lit) without screen_vblank */
    for (uint32_t i = 0; i < 3; i++) {
        uint32_t k = s_live ? (t + 40u - i * 13u) % 40u : (i == 1 ? 0u : 20u);
        uint32_t lv = k < 10u ? 256u - k * 16u : 96u;            /* lit, fading to a resting glow */
        *(volatile uint16_t*)(VDP2_CRAM + 2u * (DOT_CODE + i)) = (uint16_t)(c555(mixc(s_dot_bg, C_HI, lv)) & 0x7FFFu);
    }
}

void screen_vblank(void)
{
    if (!s_on) return;
    s_t++;
    if (s_fade_dir > 0) {
        s_fade += 256u / FADE_IN;
        if (s_fade >= 256u) { s_fade = 256u; s_fade_dir = 0; }
        offset(s_fade);
    } else if (s_fade_dir < 0 && s_hold) {
        s_hold--;
    } else if (s_fade_dir < 0) {
        s_fade = s_fade > 256u / FADE_OUT ? s_fade - 256u / FADE_OUT : 0u;
        offset(s_fade);
        if (!s_fade && !s_blank) blank_list();          /* black now: the buffers empty while the start goes on */
        else if (s_blank) s_blank++;
    }
    if (s_dot_y) dots(s_t);
}

/* ---- the card's command list ---- */

static void cmd_rect(int x, int y, int w, int h, uint16_t col)
{
    saturn_vdp1_hw_cmd_t c;
    if (w <= 0 || h <= 0 || s_slot >= CMD_MAX) return;
    saturn_vdp1_hw_encode_rect(&c, (int16_t)x, (int16_t)y, (uint16_t)w, (uint16_t)h, col);
    saturn_vdp1_hw_write_cmd((volatile uint16_t*)VDP1_VRAM, s_slot++, &c);
}

static void cmd_sprite(int x, int y, int w, int h, uint32_t tex, uint32_t lut)
{
    saturn_vdp1_hw_cmd_t c;
    if (!w || !h || s_slot >= CMD_MAX) return;
    saturn_vdp1_hw_encode_glyph(&c, (int16_t)x, (int16_t)y, (uint16_t)w, (uint16_t)h, tex, lut);
    saturn_vdp1_hw_write_cmd((volatile uint16_t*)VDP1_VRAM, s_slot++, &c);
}

static uint32_t lut_put(const uint16_t* t)
{
    uint32_t a = LUT_BASE + (s_luts < LUT_MAX ? s_luts++ : LUT_MAX - 1u) * 32u;
    for (int k = 0; k < 16; k++) *(volatile uint16_t*)(VDP1_VRAM + a + 2u * (uint32_t)k) = t[k];
    return a;
}

static uint32_t lut_ramp(uint32_t bg, uint32_t ink)
{
    uint16_t t[16];
    t[0] = 0;
    for (uint32_t k = 1; k < 16; k++) t[k] = c555(mixc(bg, ink, k * 256u / 15u));
    return lut_put(t);
}

static struct { uint32_t bg, ink, lut; } s_lc[24];
static int s_nlc;

static uint32_t lut_for(uint32_t bg, uint32_t ink)
{
    for (int i = 0; i < s_nlc; i++)
        if (s_lc[i].bg == bg && s_lc[i].ink == ink) return s_lc[i].lut;
    uint32_t l = lut_ramp(bg, ink);
    if (s_nlc < (int)(sizeof(s_lc) / sizeof(s_lc[0]))) { s_lc[s_nlc].bg = bg; s_lc[s_nlc].ink = ink; s_lc[s_nlc++].lut = l; }
    return l;
}

static int glyph(unsigned char ch) { return ch >= 0x20 && ch <= 0x80 ? ch - 0x20 : 0; }

static int text_w(int f, const char* s)
{
    uint32_t w = 0;
    for (; *s; s++) w += k_faces[f]->g[glyph((unsigned char)*s)].adv8;
    return (int)((w + 4u) >> 3);
}

static void text_at(int f, int x, int base, const char* s, uint32_t lut)
{
    const ae_face_t* fc = k_faces[f];
    uint32_t pen = (uint32_t)x << 3;
    for (; *s; s++) {
        const ae_glyph_t* g = &fc->g[glyph((unsigned char)*s)];
        if (g->w) cmd_sprite((int)((pen + 4u) >> 3) + g->xoff, base + g->yoff, (g->w + 7) & ~7, g->h,
                             s_tex_face[f] + 8u * s_goff[f][glyph((unsigned char)*s)], lut);
        pen += g->adv8;
    }
}

/* s cut to fit w with an ellipsis; out holds 104 */
static const char* fit(int f, const char* s, int w, char* out)
{
    size_t n = strlen(s);
    if (n > 100) n = 100;
    memcpy(out, s, n);
    out[n] = '\0';
    if (text_w(f, out) <= w) return out;
    while (n > 0) {
        n--;
        while (n > 0 && out[n - 1] == ' ') n--;
        out[n] = '\x80';
        out[n + 1] = '\0';
        if (text_w(f, out) <= w) break;
    }
    return out;
}

static void centred(int f, int base, const char* s, uint32_t ink, uint32_t bg, int w)
{
    char b[104];
    const char* t = fit(f, s, w, b);
    text_at(f, (320 - text_w(f, t)) / 2, base, t, lut_ramp(bg, ink));
}

/* A game's title as the menu writes it: an all-capitals disc title in title case ("THREE DIRTY DWARVES 3P" ->
 * "Three Dirty Dwarves 3P"); words with a digit and Roman numerals stay as they are. */
static void pretty(const char* in, char* out, size_t cap)
{
    size_t n = 0;
    int lower = 0, first = 1;
    for (const char* p = in; *p; p++) lower |= *p >= 'a' && *p <= 'z';
    while (*in && n + 1 < cap) {
        if (*in == ' ') { out[n++] = *in++; continue; }
        const char* e = in;
        int digit = 0, roman = 1, len = 0;
        while (*e && *e != ' ') { digit |= *e >= '0' && *e <= '9'; roman &= *e == 'I' || *e == 'V' || *e == 'X'; e++; len++; }
        static const char* const k_small[] = { "OF", "THE", "AND", "A", "AN", "IN", "ON", "TO", "VS", "VS." };
        int small = 0;
        for (unsigned k = 0; k < sizeof(k_small) / sizeof(k_small[0]); k++)
            if ((int)strlen(k_small[k]) == len && !strncmp(in, k_small[k], (size_t)len)) small = 1;
        for (int i = 0; i < len && n + 1 < cap; i++) {
            char c = in[i];
            if (!lower && !digit && !(roman && len <= 4) && c >= 'A' && c <= 'Z' && (i > 0 || (small && !first)))
                c = (char)(c - 'A' + 'a');
            out[n++] = c;
        }
        first = 0;
        in = e;
    }
    out[n] = '\0';
}

/* "..." at the end of a step becomes the ellipsis */
static void ell(char* s)
{
    size_t n = strlen(s);
    if (n >= 3 && !strcmp(s + n - 3, "...")) { s[n - 3] = '\x80'; s[n - 2] = '\0'; }
}

static void draw_card_box(int y0, int h)
{   /* the panel: the theme's 55 % over the gradient (one strip per colour), a 1 px accent edge, corners cut */
    int x0 = CARD_X, w = CARD_W;
    for (int r = 0; r < h;) {
        int y = y0 + r, in = r == 0 || r == h - 1 ? 2 : r == 1 || r == h - 2 ? 1 : 0;
        uint16_t edge = c555(mixc(card_at(y), C_ACC, 110));
        if (in || r == 0 || r == h - 1) {
            cmd_rect(x0 + in, y, w - 2 * in, 1, in == 2 || r == 0 || r == h - 1 ? edge : c555(card_at(y)));
            if (in == 1) { cmd_rect(x0 + 1, y, 1, 1, edge); cmd_rect(x0 + w - 2, y, 1, 1, edge); }
            r++;
            continue;
        }
        uint16_t col = c555(card_at(y));
        int k = r;
        while (k < h - 2 && c555(card_at(y0 + k)) == col) k++;
        cmd_rect(x0 + 1, y, w - 2, k - r, col);
        cmd_rect(x0, y, 1, k - r, edge);
        cmd_rect(x0 + w - 1, y, 1, k - r, edge);
        r = k;
    }
    cmd_rect(x0 + 24, y0 + 1, w - 48, 1, c555(mixc(card_at(y0 + 1), C_HI, 150)));   /* a highlight along the top */
}

/* Wraps s into lines of at most w pixels (at most max lines; the last is cut with an ellipsis). */
static int wrap(int f, const char* s, int w, char lines[][104], int max)
{
    int n = 0;
    while (*s && n < max) {
        size_t len = strlen(s), cut = len;
        char b[104];
        if (len > 100) len = cut = 100;
        memcpy(b, s, len);
        b[len] = '\0';
        if (text_w(f, b) > w && n < max - 1) {
            for (cut = len; cut > 0; cut--) {
                if (s[cut] != ' ' && s[cut] != '\0') continue;
                b[cut] = '\0';
                if (text_w(f, b) <= w) break;
            }
            if (!cut) cut = len;
        }
        memcpy(lines[n], s, cut);
        lines[n][cut] = '\0';
        n++;
        s += cut;
        while (*s == ' ') s++;
    }
    return n;
}

static void place(const ae_place_t* p, int i)
{
    cmd_sprite((320 - p->img->w) / 2, p->y, p->img->w, p->img->h, s_tex_img[i], lut_put(p->lut));
}

/* The status card: the header, the card and its lines, the credit. Each line is a box (its height, its baseline in it);
 * the card is the boxes plus 8 px above and below, centred under the header. A card too tall for that (a long
 * message) drops the mark and stands under AETHER over ONLINE alone. */
enum { L_TITLE, L_STATUS, L_LINE, L_DETAIL, L_DOTS, L_HINT };
static const struct { uint8_t face, h, base; } k_line[] = {
    { F_TITLE, 20, 15 }, { F_BODY, 16, 12 }, { F_BODY, 14, 11 }, { F_SMALL, 13, 10 }, { 0, 12, 3 }, { F_SMALL, 15, 12 } };
#define CREDIT_BASE 208                             /* the credit's baseline: inside the title-safe 212 */
#define BAND_BOT    196                             /* the card ends here, above the credit */

static void draw_card(void)
{
    const panel_card_t* c = &s_card;
    char title[40], status[104], detail[104], lines[5][104];
    const char* txt[10];
    uint8_t kind[10];
    int n = 0, nl = 0, h = 16, y, iw = CARD_W - 2 * CARD_PAD, top;
    const ae_place_t *word = &ae_at_word, *onl = &ae_at_online;

    title[0] = status[0] = detail[0] = '\0';
    if (c->title && c->title[0]) pretty(c->title, title, sizeof(title));
    if (c->status) { strncpy(status, c->status, sizeof(status) - 1); status[sizeof(status) - 1] = '\0'; }
    if (c->detail) { strncpy(detail, c->detail, sizeof(detail) - 1); detail[sizeof(detail) - 1] = '\0'; }
    if (c->kind == PANEL_CARD_BUSY) {
        /* main.c's captions: "Starting <game> with <name>" (cut at 36), "Starting with <name>", "Loading <game>...",
         * "Joining Aether Online...", "Back to Aether...": the game goes on the title line, the step under it */
        size_t len = strlen(status);
        if (!strncmp(status, "Starting ", 9)) {
            char* w = strstr(status + 8, " with ");
            if (w && w[6]) { strcpy(detail, "with "); strncat(detail, w + 6, 40); }
            if (w) *w = '\0';
            if (!title[0]) pretty(s_game[0] || !w ? s_game : status + 9, title, sizeof(title));
            strcpy(status, "Starting...");
        } else if (!strncmp(status, "Loading ", 8) && len > 8) {
            if (len > 11 && !strcmp(status + len - 3, "...")) status[len - 3] = '\0';
            pretty(status + 8, title, sizeof(title));
            strcpy(status, "Loading...");
        } else if (!title[0] && s_game[0]) {
            pretty(s_game, title, sizeof(title));
        }
    }
    ell(status);
    ell(detail);

    if (title[0]) { txt[n] = title; kind[n++] = L_TITLE; }
    if (c->kind == PANEL_CARD_MESSAGE) {
        nl = wrap(F_BODY, status, iw, lines, 5);
        for (int i = 0; i < nl; i++) { txt[n] = lines[i]; kind[n++] = L_LINE; }
    } else if (status[0]) {
        txt[n] = status; kind[n++] = L_STATUS;
    }
    if (detail[0]) { txt[n] = detail; kind[n++] = L_DETAIL; }
    if (c->kind == PANEL_CARD_BUSY || c->kind == PANEL_CARD_START) { txt[n] = 0; kind[n++] = L_DOTS; }
    if (c->hint && c->hint[0]) { txt[n] = c->hint; kind[n++] = L_HINT; }
    for (int i = 0; i < n; i++) h += k_line[kind[i]].h;

    top = ae_at_online.y + ae_online.h + 10;
    if (h > BAND_BOT - top) { word = &ae_at_word_c; onl = &ae_at_online_c; top = ae_at_online_c.y + ae_online.h + 12; }
    y = (top + BAND_BOT) / 2 - h / 2;
    if (y < top) y = top;

    /* the header (each image composited on the gradient where it stands, mkmark.py) */
    if (word == &ae_at_word) place(&ae_at_mark, 0);
    place(word, 1);
    place(onl, 2);

    draw_card_box(y, h);
    s_dot_y = 0;
    for (int i = 0, ly = y + 8; i < n; ly += k_line[kind[i]].h, i++) {
        int b = ly + k_line[kind[i]].base;
        uint32_t ink = kind[i] == L_TITLE ? C_TXT : kind[i] == L_STATUS ? C_HI : kind[i] == L_LINE ? C_TXT : C_DIM;
        if (kind[i] != L_DOTS) { centred(k_line[kind[i]].face, b, txt[i], ink, card_at(b - 4), iw); continue; }
        s_dot_bg = card_at(b + 3);
        for (int d = 0; d < 3; d++) {
            int x = 160 - 13 + 10 * d;
            cmd_rect(x + 1, b, 4, 6, (uint16_t)(DOT_CODE + (uint32_t)d));       /* a 6x6 dot, its corners cut */
            cmd_rect(x, b + 1, 6, 4, (uint16_t)(DOT_CODE + (uint32_t)d));
        }
        s_dot_y = (uint32_t)b;
        dots(s_t);
    }
    centred(F_SMALL, CREDIT_BASE, CREDIT, mixc(grad(CREDIT_BASE - 3), C_DIM, 200), grad(CREDIT_BASE - 3), SAFE_X1 - SAFE_X0);
}

/* ---- the panel's draw ops ---- */

static void d_begin(void* u)
{
    (void)u;
    s_box.w = 0;
    s_ntext = s_nrows = 0;
    s_cursor = -1;
    s_has_card = 0;
    s_is_room = 0;
}

static void d_room(void* u, const char* game, const char* line)
{
    (void)u;
    pretty(game ? game : "", s_room_game, sizeof(s_room_game));
    strncpy(s_room_line, line ? line : "", sizeof(s_room_line) - 1);
    s_room_line[sizeof(s_room_line) - 1] = '\0';
    s_is_room = 1;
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
    s_text[s_ntext].colour = c555(c == PANEL_CAPTION ? C_TXT : c == PANEL_GREY ? C_DIM : 0xC9D3EAu);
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

static void keep(char* dst, const char* s)
{
    dst[0] = '\0';
    if (s) { strncpy(dst, s, 103); dst[103] = '\0'; }
}

static void d_card(void* u, const panel_card_t* c)
{
    (void)u;
    s_card = *c;
    keep(s_card_buf[0], c->title); s_card.title = s_card_buf[0];
    keep(s_card_buf[1], c->status); s_card.status = s_card_buf[1];
    keep(s_card_buf[2], c->detail); s_card.detail = s_card_buf[2];
    keep(s_card_buf[3], c->hint); s_card.hint = s_card_buf[3];
    s_has_card = 1;
}

static void end_card(void)
{
    uint32_t n = 0;
    while (!(VDP1_EDSR & 2u) && ++n < 400000u) {}       /* the field's draw ends before the list is rewritten */
    s_on = 0;
    s_blank = 0;
    saturn_vdp1_hw_write_header((volatile uint16_t*)VDP1_VRAM, 320, 224);
    s_slot = SATURN_VDP1_HW_OWNED_FIRST_SLOT;
    s_luts = 0;
    draw_card();
    saturn_vdp1_hw_write_end((volatile uint16_t*)VDP1_VRAM, s_slot);
    if (s_live && s_fade < 256u && s_fade_dir <= 0) s_fade_dir = 1;   /* up from black (or back from a fade-out) */
    if (!s_live) offset(256);
    s_on = 1;
}

/* The lists: R11's window, its title bar and 8x8 rows, inside the safe area. */
static void end_list(void)
{
    const uint16_t fill = c555(card_at(s_box.y + s_box.h / 2)), light = c555(C_ACC), dark = c555(0x1C3C8Cu);
    s_on = 0;
    s_blank = 0;
    s_dot_y = 0;
    if (s_live) { s_fade = 256u; s_fade_dir = 0; }
    offset(256);
    saturn_vdp1_begin_frame();
    if (s_box.w) {
        int x = s_box.x, y = s_box.y, w = s_box.w, h = s_box.h;
        saturn_vdp1_submit_quad((int16_t)x, (int16_t)y, (uint16_t)w, (uint16_t)h, fill);
        saturn_vdp1_submit_quad((int16_t)x, (int16_t)y, (uint16_t)w, 1, light);
        saturn_vdp1_submit_quad((int16_t)x, (int16_t)y, 1, (uint16_t)h, dark);
        saturn_vdp1_submit_quad((int16_t)x, (int16_t)(y + h - 1), (uint16_t)w, 1, dark);
        saturn_vdp1_submit_quad((int16_t)(x + w - 1), (int16_t)y, 1, (uint16_t)h, dark);
        saturn_vdp1_submit_quad((int16_t)(x + 2), (int16_t)(y + 2), (uint16_t)(w - 4), 12, dark);
        saturn_vdp1_submit_quad((int16_t)(x + 2), (int16_t)(y + 14), (uint16_t)(w - 4), 1, c555(C_HI));
        int cap = 0;                             /* AETHER ONLINE at the title bar's right, when the caption leaves room */
        for (int i = 0; i < s_ntext; i++)
            if (s_text[i].y == y + 4 && s_text[i].x < x + 16) cap = (int)strlen(s_text[i].s);
        int tx = x + w - 6 - 8 * 13;
        if (x + 6 + 8 * cap + 16 <= tx) saturn_vdp1_draw_text((int16_t)tx, (int16_t)(y + 4), "AETHER ONLINE", c555(C_HI));
    }
    for (int i = 0; i < s_ntext; i++) saturn_vdp1_draw_text(s_text[i].x, s_text[i].y, s_text[i].s, s_text[i].colour);
    for (int r = 0; r < s_nrows; r++) {
        int16_t y = (int16_t)(s_list_y + PANEL_LIST_PITCH * r);
        saturn_vdp1_draw_text((int16_t)s_list_x, y, s_rows[r].text, c555(s_rows[r].grey ? C_DIM : 0xC9D3EAu));
        if (r == s_cursor) {
            saturn_vdp1_font_select(s_cursor_font);
            saturn_vdp1_draw_text((int16_t)(s_list_x - 16), y, "\x10", c555(C_HI));
            saturn_vdp1_font_select(0);
        }
    }
    saturn_vdp1_end_frame();
}

/* Our room as Aether's room screen draws it: the game and whose room on the title bar, every row in the menu's type,
 * the cursor row on an accent bar, and a member row's mark, state dot (host gold, ready green, playing amber, out dim)
 * and signal bars with its ping in the right-hand columns. */
#define PING_W 24
static void ping_col(int x1, int y, uint16_t ms, uint32_t bg)
{
    int known = ms && ms != SB_PING_NONE, n = ms <= 50 ? 3 : ms <= 120 ? 2 : 1, xb = x1 - PING_W + 2, yb = y + 7;
    uint32_t k = n == 3 ? C_GRN : n == 2 ? C_AMB : C_RED;
    char t[6];
    int len = 0;
    for (int i = 0; i < 3; i++)
        cmd_rect(xb + 3 * i, yb - 2 - 2 * i, 2, 3 + 2 * i, c555(known && i < n ? k : mixc(bg, C_DIM, 70)));
    if (known) {
        char d[6];
        int m = 0;
        unsigned v = ms > 9999u ? 9999u : ms;
        do d[m++] = (char)('0' + v % 10u); while ((v /= 10u) && m < 5);
        while (m) t[len++] = d[--m];
    } else {
        t[len++] = '-';
        t[len++] = '-';
    }
    t[len] = '\0';
    text_at(F_SMALL, x1 - text_w(F_SMALL, t), yb, t, lut_for(bg, C_DIM));
}

static void end_room(void)
{
    const uint32_t fill = card_at(s_box.y + s_box.h / 2), bar = 0x1C3C8Cu, sel = mixc(fill, C_ACC, 120);
    const int x = s_box.x, y = s_box.y, w = s_box.w, h = s_box.h, right = x + w - 8;
    char b[104];
    uint32_t n = 0;
    while (!(VDP1_EDSR & 2u) && ++n < 400000u) {}       /* the field's draw ends before the list is rewritten */
    s_on = 0;
    s_blank = 0;
    s_dot_y = 0;
    if (s_live) { s_fade = 256u; s_fade_dir = 0; }
    offset(256);
    saturn_vdp1_hw_write_header((volatile uint16_t*)VDP1_VRAM, 320, 224);
    s_slot = SATURN_VDP1_HW_OWNED_FIRST_SLOT;
    s_luts = 0;
    s_nlc = 0;
    cmd_rect(x, y, w, h, c555(fill));
    cmd_rect(x, y, w, 1, c555(C_ACC));
    cmd_rect(x, y + h - 1, w, 1, c555(bar));
    cmd_rect(x, y, 1, h, c555(bar));
    cmd_rect(x + w - 1, y, 1, h, c555(bar));
    cmd_rect(x + 2, y + 2, w - 4, 15, c555(bar));
    cmd_rect(x + 2, y + 17, w - 4, 1, c555(C_HI));
    int lw = text_w(F_SMALL, s_room_line);
    text_at(F_SMALL, right - lw, y + 13, s_room_line, lut_for(bar, C_HI));
    text_at(F_BODY, x + 6, y + 14, fit(F_BODY, s_room_game, right - lw - 10 - (x + 6), b), lut_for(bar, C_TXT));
    for (int i = 0; i < s_ntext; i++) {                 /* the hints and the footer; the caption gives way to the game */
        if (s_text[i].y == y + 4) continue;
        uint32_t ink = s_text[i].colour == c555(C_DIM) ? C_DIM : C_LIT;
        text_at(F_SMALL, s_text[i].x, s_text[i].y + 7, s_text[i].s, lut_for(fill, ink));
    }
    for (int r = 0; r < s_nrows; r++) {
        const panel_row_t* row = &s_rows[r];
        int ry = s_list_y + PANEL_LIST_PITCH * r, base = ry + 7, tx = right;
        uint32_t bg = fill, ink = row->grey ? C_DIM : C_LIT;
        if (r == s_cursor) {
            bg = sel;
            ink = C_TXT;
            cmd_rect(s_list_x - 8, ry - 1, right + 2 - (s_list_x - 8), PANEL_LIST_PITCH + 1, c555(sel));
        }
        if (row->dot) {
            static const uint32_t k_dot[] = { 0, 0, C_GOLD, C_GRN, C_AMB, C_DIM };
            ping_col(right, ry, row->ping, bg);
            tx = right - PING_W - 4;
            if (row->dot != PANEL_DOT_PLAIN) cmd_rect(tx - 4, ry + 2, 4, 4, c555(k_dot[row->dot]));
            tx -= 8;
        }
        int cut = row->mark && row->mark < (int)sizeof(row->text) ? row->mark : (int)strlen(row->text);
        if (row->mark) {
            const char* m = row->text + row->mark;
            int mw = text_w(F_SMALL, m);
            text_at(F_SMALL, tx - mw, base, m, lut_for(bg, row->dot == PANEL_DOT_READY ? C_GRN : C_HI));
            tx -= mw + 6;
        }
        char left[PANEL_ROW_W + 1];
        memcpy(left, row->text, (size_t)cut);
        while (cut > 0 && left[cut - 1] == ' ') cut--;
        left[cut] = '\0';
        text_at(F_SMALL, s_list_x, base, fit(F_SMALL, left, tx - s_list_x, b), lut_for(bg, ink));
    }
    saturn_vdp1_hw_write_end((volatile uint16_t*)VDP1_VRAM, s_slot);
    s_on = 1;
}

static void d_end(void* u)
{
    (void)u;
    if (s_has_card) end_card();
    else if (s_is_room) end_room();
    else end_list();
}

const panel_draw_t screen_ops = { 0, d_begin, d_window, d_text, d_list, d_end, d_card, d_room };
