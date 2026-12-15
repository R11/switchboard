/* aether_icons.h - Aether's button badges and header wordmarks (aether_icons.c). */
#ifndef AETHER_ICONS_INCLUDED
#define AETHER_ICONS_INCLUDED

#include <stdint.h>

/* 4 bpp, stride (w + 1) / 2. A badge's 1-8 run from the paper to its fill, 9-15 from the fill to its letter. */
typedef struct { uint8_t w, h; const uint8_t* bits; } ae_icon_t;

extern const ae_icon_t ae_icon_badge_a, ae_icon_badge_b, ae_icon_badge_x, ae_icon_badge_y, ae_icon_badge_st;
extern const ae_icon_t ae_icon_wordmark_s, ae_icon_wordmark_online;   /* "AETHER" over "ONLINE", the header's */

#endif
