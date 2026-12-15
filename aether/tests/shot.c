/* Renders the switchboard image's screens on the host: panel.c on fake_sbc.c, drawn by aether/screen.c into the
 * saturn-vdp1 host model, composed over the VDP2 back screen. Writes 320x224 PPMs; aether/tests/shot.sh runs it. */

#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include <saturn_vdp1/host.h>

#define SCREEN_HOST 1
static saturn_vdp1_host_t g_v1;
static uint16_t g_v2[0x80000 / 2], g_cram[0x800], g_regs[0x200], g_scratch;

static volatile uint16_t* hreg(uint32_t a)
{
    if (a >= 0x25F80000u && a < 0x25F80200u) return &g_regs[(a - 0x25F80000u) / 2];
    return &g_scratch;
}
#define R16(a)        (*hreg(a))
#define VDP1_VRAM     ((uintptr_t)g_v1.vram)
#define VDP1_EDSR     2u
#define VDP2_VRAM     ((uintptr_t)g_v2)
#define VDP2_CRAM     ((uintptr_t)g_cram)
#define VDP2_REG(off) g_regs[(off) / 2]
#define VDP1_PAL()    saturn_vdp1_host_install(&g_v1)
#include "../screen.c"

#include "fake_sbc.h"

#define BM 0xBEA659FFu

static void save(const char* path)
{
    static uint16_t fb[320 * 224];
    FILE* f = fopen(path, "wb");
    if (!f) { perror(path); return; }
    saturn_vdp1_host_render(&g_v1, fb, 320, 224);
    fprintf(f, "P6\n320 224\n255\n");
    for (int y = 0; y < 224; y++)
        for (int x = 0; x < 320; x++) {
            uint16_t c = fb[y * 320 + x];
            if (!c) c = g_v2[(BACK_TAB + 2u * (uint32_t)y) / 2];             /* the back screen's line colour */
            else if (!(c & 0x8000u)) c = g_cram[c & 0x7FFu];                 /* a palette code */
            uint8_t rgb[3] = { (uint8_t)((c & 31) << 3), (uint8_t)(((c >> 5) & 31) << 3), (uint8_t)(((c >> 10) & 31) << 3) };
            fwrite(rgb, 1, 3, f);
        }
    fclose(f);
    printf("%s: %u commands of %u, %u lookup tables of %u, %u not drawn\n", path, s_slot, CMD_MAX, s_luts, LUT_MAX,
           g_v1.unsupported);
}

static panel_host_t host = { 0, 0, 0, 0, " None", "SATURN ONLINE", 0, 0, 0, 2, 0, 0, 0, BM };
static panel_t P;

static sb_member_t* seat(uint8_t idx, uint8_t s, uint8_t flags, const char* name, uint16_t ping)
{
    sb_member_t* m = fake_member(idx, s, flags, name);
    m->ping = ping;
    return m;
}

/* The room in Aether's own screenshot (docs/images/online-room.webp): ten seats, two in the line, two watching. */
static void room(int hosting)
{
    fake_reset();
    fake_rooms_on();
    sbc_helper_caps |= SB_CAP_PINGS;
    fake.st.lobby = SB_LB_IN;
    fake_game(BM, SB_GAME_HERE | SB_GAME_PLAYABLE, "SATURN BOMBERMAN");
    static const char* const names[10] = { "RT12", "KAZ", "ANNA", "PETE", "YUKI", "SAM", "LEO", "DAN", "IVY", "OTTO" };
    static const uint16_t pings[10] = { 24, 62, 28, 45, 140, 35, 31, 52, 49, 110 };
    fake_room(1, SB_RF_MINE | (hosting ? SB_RF_HOST : 0), BM, 10, hosting ? "FARKUS" : "RT12", hosting ? 0 : 1);
    for (int i = 0; i < 10; i++) {
        uint8_t idx = (uint8_t)(hosting && i == 0 ? 0 : i + 1);
        fake_peer(idx ? idx : 30, names[i], SB_W_MENU, BM);
        seat(idx, (uint8_t)i, i == 0 ? SB_M_HOST : 0, hosting && i == 0 ? "FARKUS" : names[i], pings[i]);
    }
    sb_member_t* m = seat(11, SB_SEAT_NONE, 0, "MAYU", 88);
    m->line = 1;
    if (!hosting) { m = seat(0, SB_SEAT_NONE, 0, "FARKUS", SB_PING_NONE); m->line = 2; }
    seat(12, SB_SEAT_NONE, 0, "TOMMY", 40);
    seat(13, SB_SEAT_NONE, 0, "NINA", 70);
    fake.room.used = 10;
    fake.room.dmode = SB_DM_ADAPTIVE;
    fake.room.n_ready = (uint8_t)fake.room.n;
    fake.room.row[2].ready = fake.room.row[5].ready = 1;
    panel_init(&P, &host);
    panel_set_online(&P, 1, 0, "FARKUS");
    (void)panel_poll(&P);
}

static void press(unsigned b) { (void)panel_input(&P, b); (void)panel_poll(&P); }
static void shot(const char* dir, const char* name)
{
    char path[512];
    snprintf(path, sizeof(path), "%s/%s.ppm", dir, name);
    panel_draw(&P, &screen_ops);
    save(path);
}

int main(int argc, char** argv)
{
    const char* dir = argc > 1 ? argv[1] : ".";
    screen_init();
    room(0);                                    /* a guest second in the line, the cursor on MAYU as Aether's shot */
    for (int i = 0; i < 6; i++) press(PANEL_DOWN);   /* P1 down the grid, the wait button, MAYU */
    shot(dir, "lite-room-guest");
    room(1);                                    /* the host: the popup on another player's seat */
    press(PANEL_RIGHT);
    shot(dir, "lite-room-host");
    press(PANEL_A);
    shot(dir, "lite-room-popup");
    press(PANEL_B);
    press(PANEL_B);
    shot(dir, "lite-room-leave");
    host.only_game = BM;
    panel_rename(&P);
    shot(dir, "lite-name");
    return 0;
}
