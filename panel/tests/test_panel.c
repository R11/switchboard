/* Host tests for panel.c against fake_sbc.c: the rows it draws, the ask prompt, picks and greyed reasons.
 * Build and run: panel/tests/run.sh. */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "fake_sbc.h"
#include "panel.h"

#define DH 0xA007FED9u
#define LB 0x299ABC16u
#define GH 0x37B3D52Cu
#define BM 0xBEA659FFu
#define WH 0x3FF25F22u

/* ---- a screen that remembers what was drawn ---- */

typedef struct {
    int  wx, wy, ww, wh, n_text, n_rows, cursor, list_x, list_y;
    char text[8][64];
    int  text_colour[8];
    panel_row_t rows[PANEL_LIST_ROWS];
} shot_t;

static shot_t shot;

static void d_begin(void* u) { (void)u; memset(&shot, 0, sizeof(shot)); shot.cursor = -2; }
static void d_window(void* u, int x, int y, int w, int h) { (void)u; shot.wx = x; shot.wy = y; shot.ww = w; shot.wh = h; }
static void d_text(void* u, int x, int y, int c, const char* s)
{
    (void)u; (void)x; (void)y;
    if (shot.n_text < 8) { shot.text_colour[shot.n_text] = c; snprintf(shot.text[shot.n_text++], 64, "%s", s); }
}
static void d_list(void* u, int x, int y, const panel_row_t* rows, int n, int cursor)
{
    (void)u;
    shot.list_x = x;
    shot.list_y = y;
    shot.n_rows = n;
    shot.cursor = cursor;
    memcpy(shot.rows, rows, sizeof(*rows) * (size_t)n);
}
static void d_end(void* u) { (void)u; }

static const panel_draw_t screen = { 0, d_begin, d_window, d_text, d_list, d_end };

static panel_host_t host = { 0, 0, 0, 0, " None in the online folder", "SATURN ONLINE", 0, 0 };
static panel_t P;

static int fails, checks;
static const char* test_name;

#define CHECK(c, ...) do { checks++; if (!(c)) { fails++; printf("FAIL %s:%d %s: ", __FILE__, __LINE__, test_name); \
                           printf(__VA_ARGS__); printf("\n"); } } while (0)

static void draw(void) { panel_draw(&P, &screen); }

static int row_of(const char* text)
{
    draw();
    for (int i = 0; i < shot.n_rows; i++)
        if (!strcmp(shot.rows[i].text, text)) return i;
    return -1;
}

static void dump(void)
{
    for (int i = 0; i < shot.n_rows; i++)
        printf("  %c%c|%s|\n", i == shot.cursor ? '>' : ' ', shot.rows[i].grey ? 'g' : ' ', shot.rows[i].text);
}

static void expect_rows(const char* const* want, int n)
{
    draw();
    int ok = shot.n_rows == n;
    for (int i = 0; ok && i < n; i++) ok = !strcmp(shot.rows[i].text, want[i]);
    CHECK(ok, "rows differ; got:");
    if (!ok) dump();
}

static void press(unsigned b) { (void)panel_input(&P, b); }

/* moves the cursor to the row with this text and presses A */
static int choose(const char* text)
{
    int r = row_of(text);
    CHECK(r >= 0, "no row '%s'", text);
    if (r < 0) { dump(); return -1; }
    while (P.sel - P.top > r) press(PANEL_UP), draw();
    while (P.sel - P.top < r) press(PANEL_DOWN), draw();
    return panel_input(&P, PANEL_A);
}

static void start(const char* name)
{
    test_name = name;
    fake_reset();
    host.loads_discs = 0;
    host.can_leave = 0;
    panel_init(&P, &host);
    panel_set_online(&P, 1, 0, "R11");
}

static void lobby_of_four(void)
{
    fake.st.lobby = SB_LB_IN;
    fake_peer(1, "MAC", SB_W_IDLE, 0);
    fake_peer(2, "PEER", SB_W_AWAY, 0);
    fake_peer(3, "BOT3", SB_W_LOADING, DH);
    fake_peer(4, "SATIATOR", SB_W_MENU, 0);
    fake_peer(5, "GONE", SB_W_GONE, 0);
    fake_game(DH, SB_GAME_HERE | SB_GAME_PLAYABLE, "DIE HARD ARCADE");
    fake_game(GH, SB_GAME_HERE | SB_GAME_PLAYABLE, "GUARDIAN HEROES");
    fake_game(BM, SB_GAME_HERE | SB_GAME_PLAYABLE, "SATURN BOMBERMAN");
}

/* ---- tests ---- */

static void test_lobby_rows(void)
{
    start("lobby rows: statuses and the helper's games with no partner");
    lobby_of_four();
    CHECK(panel_poll(&P) == 1, "poll");
    static const char* const want[] = {
        "In the lobby",
        "Players 4",
        " MAC      IDLE",
        " PEER     OFF",
        " BOT3     LOADING DIE HARD ARCA",       /* a row is 31 characters */
        " SATIATOR IN MENU",
        "Your online games",
        " DIE HARD ARCADE          1",
        " GUARDIAN HEROES",
        " SATURN BOMBERMAN",
        "Go offline",
    };
    expect_rows(want, 11);
    CHECK(shot.cursor == 7, "cursor starts on the first game, got %d", shot.cursor);
    CHECK(!strcmp(shot.text[0], "Online - R11"), "caption '%s'", shot.text[0]);
    CHECK(shot.wx == 8 && shot.wy == 8 && shot.ww == 304 && shot.wh == 208, "window %d %d %d %d", shot.wx, shot.wy, shot.ww, shot.wh);
    CHECK(shot.list_x == 32 && shot.list_y == 24, "list at %d,%d", shot.list_x, shot.list_y);
    for (int i = 0; i < shot.n_rows; i++) CHECK(!shot.rows[i].grey, "row %d greyed with no partner", i);
}

static void test_pages(void)
{
    start("poll: every STATE page in one panel_poll, the touched bit once");
    fake.st.lobby = SB_LB_IN;
    for (int i = 1; i <= 12; i++) {
        char n[8];
        snprintf(n, sizeof(n), "P%d", i);
        fake_peer((uint8_t)i, n, SB_W_MENU, 0);
    }
    press(PANEL_DOWN);
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(strstr(fake.log, "poll 0 touched;poll 5;poll 10;games;") != 0, "log %s", fake.log);
    CHECK(row_of(" P12   IN MENU") >= 0, "the last page's row is listed");
    fake.log[0] = '\0';
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(!strstr(fake.log, "touched"), "touched is sent once: %s", fake.log);
}

static void test_partner_games(void)
{
    start("partner: playable games first, the rest greyed under their reason");
    fake.st.lobby = SB_LB_IN;
    fake.st.partner = 1;
    sb_peer_t* q = fake_peer(1, "MAC", SB_W_MENU, 0);
    q->i_ready = SB_R_PARTNER;
    fake_game(WH, SB_GAME_HERE, "WINTER HEAT");
    fake_game(DH, SB_GAME_HERE | SB_GAME_THEIRS | SB_GAME_PLAYABLE, "DIE HARD ARCADE");
    fake_game(GH, SB_GAME_THEIRS, "GUARDIAN HEROES");
    fake_game(LB, SB_GAME_THEIRS | SB_GAME_OTHER_VERSION, "LAST BRONX");
    fake_game(BM, SB_GAME_HERE | SB_GAME_THEIRS | SB_GAME_PLAYABLE, "SATURN BOMBERMAN");
    CHECK(panel_poll(&P) == 1, "poll");
    static const char* const want[] = {
        "Pick a game with MAC",
        "Players 1",
        " MAC   IN MENU          PARTNER",
        "Games with MAC",
        "  DIE HARD ARCADE",
        "  SATURN BOMBERMAN",
        " They don't have it:",
        "  WINTER HEAT",
        " You don't have it:",
        "  GUARDIAN HEROES",
        " Different version:",
        "  LAST BRONX",
        "Go offline",
    };
    expect_rows(want, 13);
    static const int grey[] = { 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 1, 0 };
    for (int i = 0; i < 13 && i < shot.n_rows; i++) CHECK(shot.rows[i].grey == grey[i], "row %d grey %d", i, shot.rows[i].grey);

    fake.log[0] = '\0';
    choose("  WINTER HEAT");
    CHECK(P.screen == PANEL_S_MESSAGE, "a greyed pick says why");
    draw();
    CHECK(!strcmp(shot.text[0], "Can't play that together"), "title '%s'", shot.text[0]);
    CHECK(!strcmp(shot.text[1], "WINTER HEAT: they don't") && !strcmp(shot.text[2], "have it."),
          "message '%s' '%s'", shot.text[1], shot.text[2]);
    CHECK(!strstr(fake.log, "pick"), "no PICK for a greyed game: %s", fake.log);
    press(PANEL_A);
    CHECK(P.screen == PANEL_S_LOBBY, "any button dismisses the message");
}

static void test_ask_prompt(void)
{
    start("ask: Accept/Decline pops up once over any screen, and closes if they cancel");
    lobby_of_four();
    CHECK(panel_poll(&P) == 1, "poll");
    choose(" PEER     OFF");
    CHECK(P.screen == PANEL_S_PLAYER, "player screen");
    fake.st.peer[0].they_ready = SB_R_THEY_ASKED;
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(panel_asking(&P), "the ask pops up over the player screen");
    draw();
    CHECK(!strcmp(shot.text[0], "MAC wants to play"), "caption '%s'", shot.text[0]);
    static const char* const ask[] = { "Accept", "Decline" };
    expect_rows(ask, 2);
    CHECK(shot.cursor == 0, "Accept first");

    fake.log[0] = '\0';
    CHECK(panel_input(&P, PANEL_A) == PANEL_EV_ACCEPTED, "Accept says so");
    CHECK(strstr(fake.log, "answer 1 1;") != 0, "ANSWER yes to MAC: %s", fake.log);
    CHECK(P.screen == PANEL_S_PLAYER, "back to the screen it popped over");

    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(!panel_asking(&P), "the same ask does not pop up twice");

    fake.st.peer[0].they_ready = 0;
    CHECK(panel_poll(&P) == 1, "poll");
    fake.st.peer[0].they_ready = SB_R_THEY_ASKED;
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(panel_asking(&P), "a new ask pops up again");
    fake.log[0] = '\0';
    press(PANEL_DOWN);
    CHECK(panel_input(&P, PANEL_A) == PANEL_EV_POLL, "Decline");
    CHECK(strstr(fake.log, "answer 1 0;") != 0, "ANSWER no: %s", fake.log);

    fake.st.peer[1].they_ready = SB_R_THEY_ASKED;
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(panel_asking(&P), "PEER's ask");
    fake.log[0] = '\0';
    press(PANEL_B);
    CHECK(strstr(fake.log, "answer 2 0;") != 0, "B declines: %s", fake.log);

    fake.st.peer[2].they_ready = SB_R_THEY_ASKED;
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(panel_asking(&P), "BOT3's ask");
    fake.st.peer[2].they_ready = 0;
    fake.log[0] = '\0';
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(!panel_asking(&P), "a withdrawn ask closes the prompt");
    CHECK(!strstr(fake.log, "answer"), "with no answer: %s", fake.log);

    panel_message(&P, "Online", "Something.");
    fake.st.peer[3].they_ready = SB_R_THEY_ASKED;
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(panel_asking(&P), "an ask pops up over a message");
    press(PANEL_A);
    CHECK(P.screen == PANEL_S_MESSAGE, "and the message comes back");
}

static void test_player_screen(void)
{
    start("player screen: ask, cancel, accept from the list");
    lobby_of_four();
    CHECK(panel_poll(&P) == 1, "poll");
    choose(" SATIATOR IN MENU");
    draw();
    CHECK(!strcmp(shot.text[0], "Online - SATIATOR"), "caption '%s'", shot.text[0]);
    static const char* const a[] = { "Ask to play", "Back" };
    expect_rows(a, 2);
    fake.log[0] = '\0';
    CHECK(panel_input(&P, PANEL_A) == PANEL_EV_POLL, "ask");
    CHECK(strstr(fake.log, "ask 4;") != 0, "ASK 4: %s", fake.log);
    CHECK(P.screen == PANEL_S_LOBBY, "back in the lobby");
    fake.st.peer[3].i_ready = SB_R_ASKED;
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of(" SATIATOR IN MENU         ASKED") >= 0, "marked ASKED");
    CHECK(row_of("Waiting for SATIATOR") == 0, "status line");
    choose(" SATIATOR IN MENU         ASKED");
    static const char* const c[] = { "Cancel the ask", "Back" };
    expect_rows(c, 2);
    fake.ok = 0;
    panel_input(&P, PANEL_A);
    CHECK(P.screen == PANEL_S_MESSAGE, "a refused request is said");
}

static void test_picks(void)
{
    start("pick: MiSTer loads it, DreamPi says put it in, the program can refuse");
    lobby_of_four();
    CHECK(panel_poll(&P) == 1, "poll");
    fake.pick_ret = 1;
    CHECK(choose(" GUARDIAN HEROES") == PANEL_EV_LOADING, "the helper loads it");
    CHECK(strstr(fake.log, "pick 37B3D52C;") != 0, "PICK GH: %s", fake.log);
    CHECK(panel_loading(&P) == GH, "loading GH");
    draw();
    CHECK(shot.n_text == 1 && !strcmp(shot.text[0], "Loading GUARDIAN HEROES"), "busy '%s'", shot.text[0]);
    CHECK(shot.wx == 40 && shot.wy == 88 && shot.ww == 240 && shot.wh == 48, "the progress box");
    CHECK(panel_input(&P, PANEL_A) == PANEL_EV_NONE && P.screen == PANEL_S_BUSY, "buttons wait while loading");
    panel_busy(&P, 0);
    CHECK(P.screen == PANEL_S_LOBBY && !panel_loading(&P), "busy ends");

    fake.pick_ret = 0;
    choose(" SATURN BOMBERMAN");
    draw();
    CHECK(P.screen == PANEL_S_MESSAGE && !strcmp(shot.text[1], "Put in SATURN BOMBERMAN."), "put in: '%s'", shot.text[1]);
    press(PANEL_A);
    CHECK(row_of("Put in SATURN BOMBERMAN") == 0, "the status line keeps it");

    fake.pick_ret = -1;
    fake.pick_error = SB_E_LAUNCH;
    choose(" DIE HARD ARCADE          1");
    draw();
    CHECK(!strcmp(shot.text[1], "The helper could not"), "launch error '%s'", shot.text[1]);
}

static const char* sd_missing(void* u, uint32_t id) { (void)u; return id == DH ? "Not on your SD card." : 0; }
static const char* sd_title(void* u, uint32_t id) { (void)u; return id == DH ? "DIE HARD (SD)" : 0; }
static int rescans;
static int sd_rescan(void* u) { (void)u; rescans++; return 1; }

static void test_menu_host(void)
{
    start("a Satiator-like host: its titles, its refusals, Back and rescan rows, LOAD after a pick");
    host.title = sd_title;
    host.missing = sd_missing;
    host.rescan = sd_rescan;
    host.loads_discs = 1;
    host.can_leave = 1;
    panel_init(&P, &host);
    panel_set_online(&P, 1, 0, "SAT");
    lobby_of_four();
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of(" DIE HARD (SD)            1") >= 0, "the program's title wins");
    CHECK(row_of("Look for games again") >= 0 && row_of("Back") >= 0, "rescan and Back rows");
    fake.log[0] = '\0';
    choose(" DIE HARD (SD)            1");
    CHECK(P.screen == PANEL_S_MESSAGE && !strstr(fake.log, "pick"), "the program refused: %s", fake.log);
    press(PANEL_A);
    fake.pick_ret = 3;
    CHECK(choose(" GUARDIAN HEROES") == PANEL_EV_POLL, "LOAD follows: poll");
    CHECK(P.screen == PANEL_S_LOBBY, "no busy box for a program that mounts it");
    fake.poll_ret = 3;
    fake.load.game = GH;
    CHECK(panel_poll(&P) == 3 && P.load.game == GH, "LOAD reaches the program");
    fake.poll_ret = 1;
    choose("Look for games again");
    CHECK(rescans == 1, "rescan");
    CHECK(choose("Back") == PANEL_EV_LEAVE, "Back leaves");
    CHECK(panel_input(&P, PANEL_B) == PANEL_EV_LEAVE, "B leaves");
    host.title = 0; host.missing = 0; host.rescan = 0;
}

static void test_partner_pick_loads(void)
{
    start("the partner's pick: the helper loads it here, once");
    fake.st.lobby = SB_LB_IN;
    fake.st.partner = 1;
    fake_peer(1, "MAC", SB_W_MENU, 0)->i_ready = SB_R_PARTNER;
    fake_game(DH, SB_GAME_HERE | SB_GAME_THEIRS | SB_GAME_PLAYABLE, "DIE HARD ARCADE");
    CHECK(panel_poll(&P) == 1, "poll");
    fake.st.want = DH;
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of("Put in DIE HARD ARCADE") == 0, "no loader here: put it in");
    CHECK(row_of("  DIE HARD ARCADE        picked") >= 0, "the pick is marked within the row");
    fake.st.want_flags = 1;
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(panel_loading(&P) == DH, "loading flag: the busy box");
    panel_busy(&P, 0);
    CHECK(panel_poll(&P) == 1 && !panel_loading(&P), "the same pick is not loaded twice");
    CHECK(row_of("Loading DIE HARD ARCADE") == 0, "status line");
}

static void test_offline(void)
{
    start("not on the call, Go offline / Go online");
    panel_set_online(&P, 0, "No helper answered", "R11");
    static const char* const want[] = { "No helper answered", "Call the helper again" };
    expect_rows(want, 2);
    CHECK(choose("Call the helper again") == PANEL_EV_CALL, "call again");
    panel_set_online(&P, 1, 0, "R11");
    lobby_of_four();
    CHECK(panel_poll(&P) == 1, "poll");
    fake.log[0] = '\0';
    choose("Go offline");
    CHECK(strstr(fake.log, "online 0;") != 0, "ONLINE 0: %s", fake.log);
    fake.st.lobby = SB_LB_OFFLINE;
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of("Offline. Go online to play") == 0, "status");
    fake.log[0] = '\0';
    choose("Go online");
    CHECK(strstr(fake.log, "online 1;") != 0, "ONLINE 1: %s", fake.log);
    fake.st.lobby = SB_LB_IN;
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(P.sel == row_of("Go offline"), "the cursor stays on the row after a rebuild");
}

static void test_scroll(void)
{
    start("a long list scrolls with three rows of margin, as the menu's picklist");
    fake.st.lobby = SB_LB_IN;
    for (int i = 0; i < SB_MAX_GAMES; i++) {
        char t[16];
        snprintf(t, sizeof(t), "GAME NUMBER %02d", i);
        fake_game(0x100u + (unsigned)i, SB_GAME_HERE | SB_GAME_PLAYABLE, t);
    }
    CHECK(panel_poll(&P) == 1, "poll");
    for (int i = 0; i < 22; i++) press(PANEL_DOWN);
    draw();
    CHECK(shot.n_rows == PANEL_LIST_ROWS, "23 rows shown, got %d", shot.n_rows);
    CHECK(shot.cursor == PANEL_LIST_ROWS - 3, "cursor three rows from the bottom, got %d", shot.cursor);
    CHECK(!strcmp(shot.rows[shot.cursor].text, " GAME NUMBER 22"), "row '%s'", shot.rows[shot.cursor].text);
}

int main(void)
{
    test_lobby_rows();
    test_pages();
    test_partner_games();
    test_ask_prompt();
    test_player_screen();
    test_picks();
    test_menu_host();
    test_partner_pick_loads();
    test_offline();
    test_scroll();
    printf("%d checks, %d failed\n", checks, fails);
    return fails != 0;
}
