/* The switchboard image's card hooks: panel.c built with SB_FRONT_AETHER against panel/tests/fake_sbc.c. The busy and message
 * screens and panel_start_only's wait line go to the card; the lists stay windows, inside the title-safe area; a
 * program without a card hook gets the windows. Build and run: aether/tests/run.sh. */

#include <stdio.h>
#include <string.h>

#include "fake_sbc.h"
#include "panel.h"

#define BM 0xBEA659FFu

typedef struct {
    int  n_card, n_window, n_text, n_rows, wx, wy, ww, wh;
    int  kind;
    char title[64], status[64], detail[64], hint[64], text[8][64];
} shot_t;

static shot_t shot;

static void cp(char* dst, const char* s) { snprintf(dst, 64, "%s", s ? s : "(null)"); }
static void d_begin(void* u) { (void)u; memset(&shot, 0, sizeof(shot)); shot.kind = -1; }
static void d_window(void* u, int x, int y, int w, int h)
{
    (void)u;
    shot.n_window++;
    shot.wx = x; shot.wy = y; shot.ww = w; shot.wh = h;
}
static void d_text(void* u, int x, int y, int c, const char* s)
{
    (void)u; (void)x; (void)y; (void)c;
    if (shot.n_text < 8) cp(shot.text[shot.n_text++], s);
}
static void d_list(void* u, int x, int y, const panel_row_t* rows, int n, int cursor)
{
    (void)u; (void)x; (void)y; (void)rows; (void)cursor;
    shot.n_rows = n;
}
static void d_end(void* u) { (void)u; }
static void d_card(void* u, const panel_card_t* c)
{
    (void)u;
    shot.n_card++;
    shot.kind = c->kind;
    cp(shot.title, c->title);
    cp(shot.status, c->status);
    cp(shot.detail, c->detail);
    cp(shot.hint, c->hint);
}

static const panel_draw_t with_card = { 0, d_begin, d_window, d_text, d_list, d_end, d_card };
static const panel_draw_t no_card = { 0, d_begin, d_window, d_text, d_list, d_end, 0 };

static panel_host_t host = { 0, 0, 0, 0, " None in the online folder", "SATURN ONLINE", 0, 0, 0, 0, 0, 0, 0, 0 };
static panel_t P;
static int fails, checks;
static const char* test_name;

#define CHECK(c, ...) do { checks++; if (!(c)) { fails++; printf("FAIL %s:%d %s: ", __FILE__, __LINE__, test_name); \
                           printf(__VA_ARGS__); printf("\n"); } } while (0)

static void start(const char* name)
{
    test_name = name;
    fake_reset();
    panel_init(&P, &host);
    panel_set_online(&P, 1, 0, "R11");
}

/* panel/tests/test_panel.c's bm_start: a Bomberman room whose start is loading; we are a member or the host */
static void start_only(uint8_t phase, int hosting)
{
    fake_rooms_on();
    fake.st.lobby = SB_LB_IN;
    fake_peer(1, "MAC", SB_W_MENU, BM);
    fake_peer(2, "PEER", SB_W_MENU, 0);
    fake_game(BM, SB_GAME_HERE | SB_GAME_PLAYABLE, "SATURN BOMBERMAN");
    fake_room(1, SB_RF_MINE | SB_RF_PLAYING | (hosting ? SB_RF_HOST : 0), BM, 12, hosting ? "R11" : "MAC",
              hosting ? 0 : 1);
    fake_member(hosting ? 0 : 1, 0, SB_M_HOST | SB_M_LOADED, hosting ? "R11" : "MAC");
    fake_member(hosting ? 1 : 0, 1, SB_M_LOADING, hosting ? "MAC" : "R11");
    fake_member(2, 2, SB_M_LOADING, "PEER");
    fake.room.phase = phase;
    fake.room.used = 12;
    fake.st.want = BM;
    sbc_room_secs = phase == SB_PH_IDLE ? 0xFF : 45;
    panel_start_only(&P, 1);
    CHECK(panel_poll(&P) == 1, "poll");
}

static void test_busy_and_message(void)
{
    start("card: the busy screen");
    panel_busy(&P, "Back to the Satiator menu...");
    panel_draw(&P, &with_card);
    CHECK(shot.n_card == 1 && shot.kind == PANEL_CARD_BUSY, "a busy card (%d, kind %d)", shot.n_card, shot.kind);
    CHECK(!strcmp(shot.status, "Back to the Satiator menu..."), "status '%s'", shot.status);
    CHECK(shot.n_window == 0 && shot.n_text == 0, "no window, no text");

    start("card: a message");
    panel_message(&P, "Online", "The Satiator menu did not load.");
    panel_draw(&P, &with_card);
    CHECK(shot.n_card == 1 && shot.kind == PANEL_CARD_MESSAGE, "a message card (kind %d)", shot.kind);
    CHECK(!strcmp(shot.title, "Online") && !strcmp(shot.status, "The Satiator menu did not load."),
          "'%s' / '%s'", shot.title, shot.status);
    CHECK(!strcmp(shot.hint, "A: OK"), "hint '%s'", shot.hint);
    CHECK(shot.n_window == 0, "no window");

    start("card: without a card hook, the windows");
    panel_busy(&P, "Connecting...");
    panel_draw(&P, &no_card);
    CHECK(shot.n_card == 0 && shot.n_window == 1, "a window (%d)", shot.n_window);
    panel_message(&P, "Online", "No Satiator answered.");
    panel_draw(&P, &no_card);
    CHECK(shot.n_card == 0 && shot.n_window == 1, "a window (%d)", shot.n_window);
}

static void test_start_only(void)
{
    start("card: the start-only wait line (a member)");
    start_only(SB_PH_LOADING, 0);
    panel_draw(&P, &with_card);
    CHECK(shot.n_card == 1 && shot.kind == PANEL_CARD_START, "a start card (kind %d)", shot.kind);
    CHECK(shot.n_window == 0 && shot.n_rows == 0, "no window, no list");
    CHECK(!strcmp(shot.title, "SATURN BOMBERMAN"), "title '%s'", shot.title);
    CHECK(!strcmp(shot.status, "Waiting for PEER to load"), "status '%s'", shot.status);
    CHECK(!strcmp(shot.hint, "A+B+C+Start: leave"), "hint '%s'", shot.hint);
    CHECK(!strstr(shot.hint, "room") && !strstr(shot.status, "room"), "no room prompt");
    fake.room.row[2].flags = SB_M_LOADED;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    panel_draw(&P, &with_card);
    CHECK(!strcmp(shot.status, "Everyone is in - starting"), "status '%s'", shot.status);

    start("card: NAME did not load");
    start_only(SB_PH_WAITING, 0);
    panel_draw(&P, &with_card);
    CHECK(!strcmp(shot.status, "PEER did not load"), "status '%s'", shot.status);

    start("card: the host's wait line");
    start_only(SB_PH_LOADING, 1);
    panel_draw(&P, &with_card);
    CHECK(shot.kind == PANEL_CARD_START && !strcmp(shot.hint, "A+B+C+Start: cancel the start"), "hint '%s'", shot.hint);

    start("card: the start is cancelled: back to the menu, then the busy card");
    start_only(SB_PH_LOADING, 0);
    fake.room.phase = SB_PH_IDLE;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1 && panel_input(&P, 0) == PANEL_EV_RETURN, "back to the menu");
    panel_busy(&P, "Back to the Satiator menu...");
    panel_draw(&P, &with_card);
    CHECK(shot.kind == PANEL_CARD_BUSY && !strcmp(shot.status, "Back to the Satiator menu..."), "status '%s'",
          shot.status);

    start("card: the wait line without a card hook is the default build's box");
    start_only(SB_PH_LOADING, 0);
    panel_draw(&P, &no_card);
    CHECK(shot.n_card == 0 && shot.n_window == 1 && shot.n_text == 3, "window %d, %d texts", shot.n_window, shot.n_text);
    CHECK(!strcmp(shot.text[0], "SATURN BOMBERMAN") && !strcmp(shot.text[1], "Waiting for PEER to load") &&
          !strcmp(shot.text[2], "A+B+C+Start: leave"), "'%s' '%s' '%s'", shot.text[0], shot.text[1], shot.text[2]);
}

static void test_lists(void)
{
    start("card: a room off a MiSTer is the list, inside the title-safe area");
    start_only(SB_PH_LOADING, 0);
    panel_start_only(&P, 0);
    CHECK(panel_poll(&P) == 1, "poll");
    panel_draw(&P, &with_card);
    CHECK(shot.n_card == 0 && shot.n_window == 1 && shot.n_rows > 0, "the list (%d rows)", shot.n_rows);
    CHECK(shot.wx == PANEL_WIN_X && shot.wy == PANEL_WIN_Y && shot.ww == PANEL_WIN_W && shot.wh == PANEL_WIN_H,
          "window %d,%d %dx%d", shot.wx, shot.wy, shot.ww, shot.wh);
    CHECK(shot.wx >= 16 && shot.wx + shot.ww <= 304 && shot.wy >= 12 && shot.wy + shot.wh <= 212, "title-safe");
}

int main(void)
{
    test_busy_and_message();
    test_start_only();
    test_lists();
    printf("test_card: %d checks, %d failed\n", checks, fails);
    return fails != 0;
}
