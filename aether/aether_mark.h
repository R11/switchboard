/* aether_mark.h - made by mkmark.py; do not edit. The Aether Online screen's art and type (screen.c). */
#ifndef AETHER_MARK_INCLUDED
#define AETHER_MARK_INCLUDED

#include <stdint.h>

/* the background gradient, 0xRRGGBB, first line to last (the menu's Saturn theme) */
#define AE_GRAD_TOP 0x1C3C8Cu
#define AE_GRAD_BOT 0x0A1438u

/* an image: w a multiple of 8, 4 bpp (high nibble left), index 0 transparent */
typedef struct { uint16_t w, h; const uint8_t* bits; } ae_img_t;
/* an image where it stands, with its colours there (its entries composited on the gradient), RGB555 */
typedef struct { const ae_img_t* img; int16_t y; uint16_t lut[16]; } ae_place_t;
/* a glyph: its ink w x h (w 0: none) as nibbles row after row from a byte boundary; offsets from the pen on the
 * baseline; the advance in 1/8 px */
typedef struct { uint8_t w, h; int8_t xoff, yoff; uint8_t adv8; } ae_glyph_t;
/* vram: the bytes the face takes in VDP1 VRAM, each glyph padded to 8 px rows and 8-byte aligned */
typedef struct { uint8_t asc, desc; uint16_t vram; const ae_glyph_t* g; const uint8_t* bits; } ae_face_t;
#define AE_GLYPH_MAX 120    /* the most bytes a glyph takes in 8 px rows */

#define AE_CH_DOT "\x7F"            /* the middle dot */
#define AE_CH_ELL "\x80"            /* the ellipsis */
#define AE_GLYPHS 97

extern const ae_img_t ae_mark;      /* 88x54 */
extern const ae_img_t ae_word;      /* 96x15 */
extern const ae_img_t ae_online;    /* 96x9 */
extern const ae_place_t ae_at_mark;    /* at y 14 */
extern const ae_place_t ae_at_word;    /* at y 74 */
extern const ae_place_t ae_at_online;  /* at y 93 */
extern const ae_place_t ae_at_word_c;  /* at y 20 */
extern const ae_place_t ae_at_online_c;/* at y 39 */
extern const ae_face_t ae_face_title;  /* Noto Sans JP 15 px, weight 600 */
extern const ae_face_t ae_face_body;   /* Noto Sans JP 11 px, weight 500 */
extern const ae_face_t ae_face_small;  /* Noto Sans JP 9 px, weight 500 */

#endif
