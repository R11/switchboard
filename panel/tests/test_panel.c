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
#define LT 0x4C4E4B54u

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

static panel_host_t host = { 0, 0, 0, 0, " None in the online folder", "SATURN ONLINE", 0, 0, 0, 0, 0, 0, 0, 0 };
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

/* moves the cursor to the row with this text (UP and DOWN, as a player would); 1 when it got there */
static int cursor_to(const char* text)
{
    int r = row_of(text);
    CHECK(r >= 0, "no row '%s'", text);
    if (r < 0) { dump(); return 0; }
    for (int n = 0; shot.cursor > r && n < PANEL_MAX_ROWS; n++) press(PANEL_UP), r = row_of(text);
    for (int n = 0; shot.cursor < r && n < PANEL_MAX_ROWS; n++) press(PANEL_DOWN), r = row_of(text);
    CHECK(shot.cursor == r, "the cursor cannot reach '%s'", text);
    return shot.cursor == r;
}

/* moves the cursor to the row with this text and presses A */
static int choose(const char* text)
{
    return cursor_to(text) ? panel_input(&P, PANEL_A) : -1;
}

/* A console that comes onto the call already in a room opens that room's screen by itself. */
static void in_room_at_boot(void)
{
    CHECK(P.screen == PANEL_S_ROOM, "booted in a room: its screen is up (screen %d)", P.screen);
}

static void start(const char* name)
{
    test_name = name;
    fake_reset();
    host.loads_discs = 0;
    host.can_leave = 0;
    host.back_to_lobby = host.can_rename = 0;
    host.exit_row = 0;
    host.offline_rows = 0;
    host.n_offline_rows = 0;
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

static void test_returning_row(void)
{
    start("lobby rows: a player who left a game for the room says Returning");
    fake.st.lobby = SB_LB_IN;
    fake_peer(1, "MAC", SB_W_RETURNING, 0);
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of(" MAC   Returning") >= 0, "no Returning row");
    if (row_of(" MAC   Returning") < 0) dump();
}

static void test_lobby_rows(void)
{
    start("lobby rows: statuses and the helper's games with no partner");
    lobby_of_four();
    CHECK(panel_poll(&P) == 1, "poll");
    static const char* const want[] = {
        "In the lobby",
        "Players here: you + 4",
        " MAC      Idle",
        " PEER     Off",
        " BOT3     Loading DIE HARD ARCA",       /* a row is 31 characters */
        " SATIATOR In lobby",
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
    CHECK(row_of(" P12   In lobby") >= 0, "the last page's row is listed");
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
        "Players here: you + 1",
        " MAC   In lobby         PARTNER",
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
    choose(" PEER     Off");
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
    choose(" SATIATOR In lobby");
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
    CHECK(row_of(" SATIATOR In lobby        ASKED") >= 0, "marked ASKED");
    CHECK(row_of("Waiting for SATIATOR") == 0, "status line");
    choose(" SATIATOR In lobby        ASKED");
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
    draw();
    CHECK(P.screen == PANEL_S_CONFIRM && !strcmp(shot.text[0], "Go offline?"), "asked first: '%s'", shot.text[0]);
    CHECK(!strcmp(shot.rows[shot.cursor].text, "Cancel"), "the cursor starts on Cancel");
    CHECK(!strstr(fake.log, "online"), "nothing sent yet: %s", fake.log);
    press(PANEL_B);
    CHECK(P.screen == PANEL_S_LOBBY && !strstr(fake.log, "online"), "B cancels");
    choose("Go offline");
    choose("Go offline");
    CHECK(strstr(fake.log, "online 0;") != 0, "ONLINE 0: %s", fake.log);
    fake.st.lobby = SB_LB_OFFLINE;
    host.can_rename = 1;                         /* a harmless row for the cursor to stray to */
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of("Offline. Go online to play") == 0, "status");
    CHECK(row_of(" MAC      Idle") < 0 && row_of("Your online games") < 0, "offline: nobody listed, no games");
    CHECK(P.sel == row_of("Go online"), "offline: the cursor on Go online (%d)", P.sel);
    fake.log[0] = '\0';
    choose("Go online");
    CHECK(strstr(fake.log, "online 1;") != 0, "ONLINE 1: %s", fake.log);
    fake.st.lobby = SB_LB_IN;
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(P.sel != row_of("Go offline") && P.sel == row_of(" DIE HARD ARCADE          1"),
          "online again: the cursor goes to the default row, not to Go offline (%d)", P.sel);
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
    press(PANEL_LEFT);
    draw();
    CHECK(P.sel == row_of(" GAME NUMBER 00"), "a page up stops on the first game, not a heading: %d", P.sel);
    CHECK(P.top == 0 && shot.cursor == 3, "and scrolls the status line back into view (top %d)", P.top);
}


/* ---- rooms ---- */

/* A first-screen row with its count right-aligned: "Players      2". */
static const char* counted(const char* label, int n)
{
    static char b[4][40];
    static int k;
    char num[8];
    k = (k + 1) & 3;
    snprintf(num, sizeof(num), "%d", n);
    snprintf(b[k], sizeof(b[k]), "%-*s%s", PANEL_ROW_W - (int)strlen(num), label, num);
    return b[k];
}

/* The first row of a room in the room list: " HOST's room", then the tail at the right edge. */
static const char* room_row(const char* host_name, const char* tail)
{
    static char b[4][40];
    static int k;
    char lead[24];
    k = (k + 1) & 3;
    snprintf(lead, sizeof(lead), " %s's room", host_name);
    snprintf(b[k], sizeof(b[k]), "%-*s%s", PANEL_ROW_W - (int)strlen(tail), lead, tail);
    return b[k];
}

static void rooms_lobby(void)
{
    fake_rooms_on();
    fake.st.lobby = SB_LB_IN;
    fake_peer(1, "MAC", SB_W_MENU, 0);
    fake_peer(2, "PEER", SB_W_MENU, 0);
    fake_game(DH, SB_GAME_HERE | SB_GAME_PLAYABLE, "DIE HARD ARCADE");
    fake_game(BM, SB_GAME_HERE | SB_GAME_PLAYABLE, "SATURN BOMBERMAN");
    sb_room_entry_t* e = fake_room(1, 0, BM, 8, "PEER", 2);
    e->idx[e->n_idx++] = 2;
    e->members = e->taken = 1;
}

static void test_rooms_lobby_and_join(void)
{
    start("rooms: the first screen is the rooms; join a public one");
    rooms_lobby();
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(strstr(fake.log, "rooms;room;") != 0, "ROOMS? and ROOM? after the STATE: %s", fake.log);
    const char* peers_room = room_row("PEER", "1/8 PUBLIC");
    const char* const want[] = {
        "In the lobby",
        "Create a room",
        counted("Rooms", 1),
        peers_room,
        "   SATURN BOMBERMAN",
        counted("Players", 2),
        counted("Games", 2),
        "More: go offline",
    };
    expect_rows(want, 8);
    CHECK(!strcmp(shot.rows[shot.cursor].text, "Create a room"), "the lobby opens on Create a room, not a game");
    fake.log[0] = '\0';
    CHECK(panel_poll(&P) == 1 && !strstr(fake.log, "room"), "unchanged gens: no ROOMS?: %s", fake.log);

    choose(peers_room);
    CHECK(P.screen == PANEL_S_RJOIN, "the room's screen");
    static const char* const j[] = { "Game: SATURN BOMBERMAN", "Seats 1/8", "In it: PEER", "Join", "Join to watch", "Back" };
    expect_rows(j, 6);
    fake.log[0] = '\0';
    CHECK(choose("Join") == PANEL_EV_POLL, "join");
    CHECK(strstr(fake.log, "do 2 1 0;") != 0, "ROOM_DO JOIN room 1: %s", fake.log);
    CHECK(P.screen == PANEL_S_LOBBY, "back while the host takes it");

    fake.rooms.room[0].flags = SB_RF_MINE;       /* the host took us: P2 */
    fake.rooms.room[0].n_idx = fake.rooms.room[0].members = fake.rooms.room[0].taken = 0;
    fake.room.handle = 1;
    fake.room.flags = SB_RF_MINE;
    fake.room.game = BM;
    fake.room.seats = 8;
    fake.room.host = 2;
    fake_member(2, 0, SB_M_HOST, "PEER");
    fake_member(0, 1, 0, "R11");
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(P.screen == PANEL_S_ROOM, "the room opens once we are in it");
    static const char* const r[] = {
        "Host: PEER", "Game: SATURN BOMBERMAN", "Public room", "  Anyone in the lobby can join", "Seats 2/8",
        " P1 PEER                   HOST", " P2 R11", " + 6 open seats",
        "Watch only", "Leave the room", "Back",
    };
    expect_rows(r, 11);
    CHECK(shot.rows[1].grey && shot.rows[2].grey, "not the host: the game and privacy are greyed");
    choose(" + 6 open seats");
    draw();
    CHECK(!strcmp(shot.rows[shot.cursor].text, " P3 -"), "expanded, on the first open seat: '%s'", shot.rows[shot.cursor].text);
    CHECK(row_of(" P8 -") >= 0 && row_of(" - Fewer rows") >= 0, "every seat, and a way back");
    fake.log[0] = '\0';
    choose(" P3 -");
    CHECK(strstr(fake.log, "do 8 2 0;") != 0 && P.screen == PANEL_S_ROOM, "a seat of the game: one press: %s", fake.log);
    choose(" - Fewer rows");
    CHECK(row_of(" P3 -") < 0 && row_of(" + 6 open seats") >= 0, "compact again");
    fake.log[0] = '\0';
    choose(" P1 PEER                   HOST");
    CHECK(strstr(fake.log, "do 9 0 0;") != 0, "an occupied seat is a request: %s", fake.log);
    CHECK(P.screen == PANEL_S_ROOM, "no message box over the room: screen %d", P.screen);
    fake.room.row[1].flags = SB_M_WANTS;
    fake.room.row[1].req = 0;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of("Asked the host for P1") == 0, "the room's status row says what we asked");
    CHECK(row_of(" P2 R11                WANTS P1") >= 0, "and our row");
    fake.room.row[1].flags = 0;
    fake.room.row[1].req = SB_SEAT_NONE;
    fake.room.news_seq = 1;
    snprintf(fake.room.news, sizeof(fake.room.news), "The host did not give you P1");
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of("The host did not give you P1") == 0, "the helper's news when the host ignores it");
    fake.room.news_seq = 0;
    fake.room.news[0] = '\0';
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    fake.log[0] = '\0';
    choose("Watch only");
    CHECK(strstr(fake.log, "do 8 255 0;") != 0, "detach: %s", fake.log);
    press(PANEL_B);
    CHECK(row_of("In PEER's room") == 0, "the lobby's status line");
    char yours[40];
    snprintf(yours, sizeof(yours), "%-26s%s", "   SATURN BOMBERMAN", "YOURS");
    CHECK(row_of(room_row("PEER", "2/8 PUBLIC")) == 2 && row_of(yours) == 3, "our room first, marked under its name");
    CHECK(row_of("Create a room") < 0, "no Create while in a room");
    choose(counted("Players", 2));
    CHECK(P.screen == PANEL_S_PLAYERS, "the players' screen");
    static const char* const pl[] = { "Players here: you + 2", " MAC   In lobby", " PEER  In PEER's room", "Back" };
    expect_rows(pl, 4);
}

static void host_room(void)
{
    fake_rooms_on();
    fake.st.lobby = SB_LB_IN;
    fake_peer(1, "MAC", SB_W_MENU, 0);
    fake_peer(2, "PEER", SB_W_MENU, 0);
    fake_game(DH, SB_GAME_HERE | SB_GAME_PLAYABLE, "DIE HARD ARCADE");
    fake_game(BM, SB_GAME_HERE, "SATURN BOMBERMAN");
    fake_game(GH, SB_GAME_THEIRS, "GUARDIAN HEROES");
    fake_room(1, SB_RF_MINE | SB_RF_HOST, 0, 8, "R11", 0);
    fake_member(0, 0, SB_M_HOST, "R11");
}

static void test_rooms_host(void)
{
    start("rooms: the host picks the game (warned), privacy, start, invites, moves and requests");
    host_room();
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    CHECK(P.screen == PANEL_S_ROOM, "our room");
    static const char* const r[] = {
        "Waiting for players", "Game: none yet", "Public room", "  Anyone in the lobby can join", "Seats 1/8",
        " P1 R11                    HOST", " + 7 open seats", "Start the game", "Invite a player", "Leave the room", "Back",
    };
    expect_rows(r, 11);
    CHECK(shot.rows[7].grey, "alone: Start is greyed");
    choose("Game: none yet");
    static const char* const g[] = { "The room's game", "  DIE HARD ARCADE", "  SATURN BOMBERMAN",
                                     " Grey: not everyone has it", "Back" };
    expect_rows(g, 5);
    draw();
    CHECK(shot.cursor == 1 && !shot.rows[1].grey && shot.rows[2].grey, "title order, on the first game; grey: not everyone");
    fake.room_ret = 2;
    fake.log[0] = '\0';
    choose("  SATURN BOMBERMAN");
    CHECK(strstr(fake.log, "do 6 0 BEA659FF;") != 0, "GAME: %s", fake.log);
    draw();
    CHECK(P.screen == PANEL_S_MESSAGE && !strcmp(shot.text[0], "Not everyone has it"), "warned: '%s'", shot.text[0]);
    CHECK(!strcmp(shot.text[1], "2 players don't have"), "'%s'", shot.text[1]);
    press(PANEL_A);
    CHECK(P.screen == PANEL_S_ROOM, "back in the room");
    fake.room_ret = 0;
    fake.log[0] = '\0';
    choose("Public room");
    CHECK(strstr(fake.log, "do 7 1 0;") != 0, "make it private: %s", fake.log);
    fake.log[0] = '\0';
    cursor_to("Invite a player");
    press(PANEL_UP);
    draw();
    CHECK(!strcmp(shot.rows[shot.cursor].text, " + 7 open seats"), "alone: the cursor skips Start, on '%s'",
          shot.rows[shot.cursor].text);
    press(PANEL_START);
    CHECK(!strstr(fake.log, "do 11"), "no START alone, not even the button: %s", fake.log);
    choose("Invite a player");
    static const char* const inv[] = { "Invite a player", " MAC          In lobby", " PEER         In lobby", "Back" };
    expect_rows(inv, 4);
    fake.log[0] = '\0';
    choose(" MAC          In lobby");
    CHECK(strstr(fake.log, "do 4 1 0;") != 0 && P.screen == PANEL_S_ROOM, "INVITE MAC: %s", fake.log);

    fake_member(1, 1, 0, "MAC");
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of("You are the host") == 0 && shot.rows[row_of("Start the game")].grey, "no game yet: Start is greyed");
    CHECK(!strstr(shot.text[1], "START"), "and the footer has no START: '%s'", shot.text[1]);
    fake.log[0] = '\0';
    press(PANEL_START);
    CHECK(!strstr(fake.log, "do 11"), "no START without a game: %s", fake.log);
    fake.room.game = fake.rooms.room[0].game = DH;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(!shot.rows[row_of("Start the game")].grey, "someone's in and a game: Start");
    fake.room_ret = -1;
    fake.room_error = SB_E_NO_GAME;
    choose("Start the game");
    draw();
    CHECK(P.screen == PANEL_S_MESSAGE && !strcmp(shot.text[1], "Pick the room's game"), "refused: '%s'", shot.text[1]);
    press(PANEL_A);
    fake.room_ret = 0;
    fake.log[0] = '\0';
    draw();
    CHECK(strstr(shot.text[1], "START: Start") != 0, "the footer names the START button: '%s'", shot.text[1]);
    press(PANEL_START);
    CHECK(strstr(fake.log, "do 11 0 0;") != 0, "the START button starts it: %s", fake.log);
    fake.log[0] = '\0';
    choose("Start the game");
    CHECK(strstr(fake.log, "do 11 0 0;") != 0, "START: %s", fake.log);
    choose(" P2 MAC");
    CHECK(P.screen == PANEL_S_MEMBER, "the host's member screen");
    CHECK(row_of("Move to P1 (swap with R11)") == 0 && row_of("Move to P3") == 1 && row_of("Watch only") == 7 &&
          row_of("Remove from the room") == 8, "moves, then watch, then remove");
    fake.log[0] = '\0';
    choose("Remove from the room");
    draw();
    CHECK(P.screen == PANEL_S_CONFIRM && !strcmp(shot.text[0], "Remove MAC?"), "asked: '%s'", shot.text[0]);
    CHECK(!strcmp(shot.rows[shot.cursor].text, "Cancel"), "on Cancel first");
    press(PANEL_A);
    CHECK(P.screen == PANEL_S_MEMBER && !strstr(fake.log, "do 14"), "Cancel: nothing: %s", fake.log);
    choose("Remove from the room");
    choose("Remove");
    CHECK(strstr(fake.log, "do 14 1 0;") != 0 && P.screen == PANEL_S_ROOM, "KICK MAC: %s", fake.log);
    choose(" P2 MAC");
    fake.log[0] = '\0';
    choose("Move to P1 (swap with R11)");
    CHECK(strstr(fake.log, "do 8 0 1;") != 0 && P.screen == PANEL_S_ROOM, "SEAT P1 for MAC: %s", fake.log);

    fake.room.row[1].flags |= SB_M_WANTS;
    fake.room.row[1].req = 0;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(panel_asking(&P), "a request pops up for the host");
    draw();
    CHECK(!strcmp(shot.text[0], "MAC wants P1"), "caption '%s'", shot.text[0]);
    static const char* const q[] = { "Give it", "Ignore" };
    expect_rows(q, 2);
    fake.log[0] = '\0';
    CHECK(panel_input(&P, PANEL_A) == PANEL_EV_POLL, "give");
    CHECK(strstr(fake.log, "do 10 1 1;") != 0 && P.screen == PANEL_S_ROOM, "GRANT MAC yes: %s", fake.log);
    CHECK(panel_poll(&P) == 1 && !panel_asking(&P), "once");
    CHECK(row_of(" P2 MAC                WANTS P1") >= 0, "the request is marked on its row");
}

static void bm_start(uint8_t phase, int hosting)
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
    sbc_room_secs = phase == SB_PH_IDLE ? 0xFF : 45;      /* idle: no countdown (STATE says 0xFF) */
}

static void test_room_start_feedback(void)
{
    start("rooms: after Start every console sees who is loading, with a countdown; the host can cancel");
    bm_start(SB_PH_LOADING, 1);
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    CHECK(P.screen == PANEL_S_ROOM, "our room");
    draw();
    CHECK(!strcmp(shot.rows[0].text, "Starting SATURN BOMBERMAN"), "'%s'", shot.rows[0].text);
    CHECK(!strcmp(shot.rows[1].text, "Waiting for 2 to load  45 s"), "'%s'", shot.rows[1].text);
    CHECK(!strcmp(shot.rows[2].text, " MAC, PEER"), "'%s'", shot.rows[2].text);
    CHECK(row_of(" P1  R11                  READY") >= 0 && row_of(" P2  MAC                LOADING") >= 0, "marks");
    CHECK(row_of("Start the game") < 0, "no second Start while it starts");
    sbc_room_secs = 44;
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of("Waiting for 2 to load  44 s") == 1, "the countdown moves with STATE");
    fake.log[0] = '\0';
    choose("Cancel the start");
    CHECK(strstr(fake.log, "do 12 3 0;") != 0, "DECIDE cancel: %s", fake.log);

    start("rooms: a member sees the same start, without the host's choices");
    bm_start(SB_PH_LOADING, 0);
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    CHECK(row_of("Starting SATURN BOMBERMAN") == 0 && row_of(" R11, PEER") == 2, "who is loading");
    CHECK(row_of("Cancel the start") < 0 && row_of("Leave the room") >= 0, "no host choices; leave stays");

    start("rooms: a Start pressed while the game starts says so");
    bm_start(SB_PH_IDLE, 1);
    fake.room.flags &= (uint8_t)~SB_RF_PLAYING;
    fake.room.row[1].flags = fake.room.row[2].flags = 0;
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    fake.room_ret = -1;
    fake.room_error = SB_E_STARTING;
    choose("Start the game");
    draw();
    CHECK(P.screen == PANEL_S_MESSAGE && strstr(shot.text[1], "The game is starting") == shot.text[1], "'%s'",
          shot.text[1]);
}

static void test_room_start_countdown(void)
{
    start("rooms: the host's Start counts down on every console first; the host can cancel it");
    bm_start(SB_PH_IDLE, 1);
    fake.room.flags &= (uint8_t)~SB_RF_PLAYING;
    fake.room.row[1].flags = fake.room.row[2].flags = 0;
    fake.st.want = 0;
    sbc_room_secs = 4;
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    CHECK(row_of("Starting in 4 s") == 0, "the seconds from STATE");
    CHECK(row_of("Start the game") < 0 && row_of("Cancel the start") >= 0, "Start is Cancel while it counts");
    sbc_room_secs = 3;
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of("Starting in 3 s") == 0, "it moves with STATE");
    fake.log[0] = '\0';
    choose("Cancel the start");
    CHECK(strstr(fake.log, "do 12 3 0;") != 0, "DECIDE cancel: %s", fake.log);
    sbc_room_secs = 0xFF;
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of("Starting in 3 s") < 0 && row_of("Start the game") >= 0, "cancelled: Start again");

    start("rooms: a member sees the countdown, without the cancel");
    bm_start(SB_PH_IDLE, 0);
    fake.room.flags &= (uint8_t)~SB_RF_PLAYING;
    fake.room.row[1].flags = fake.room.row[2].flags = 0;
    fake.st.want = 0;
    sbc_room_secs = 5;
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    CHECK(row_of("Starting in 5 s") == 0, "the same seconds");
    CHECK(row_of("Cancel the start") < 0 && row_of("Leave the room") >= 0, "no cancel; leave stays");
}

static void test_room_start_without_them(void)
{
    start("rooms: consoles that did not load: the host is asked once, B waits");
    bm_start(SB_PH_LOADING, 1);
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    fake.room.phase = SB_PH_WAITING;
    sbc_room_secs = 230;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1 && panel_asking(&P), "the prompt pops up");
    draw();
    CHECK(!strcmp(shot.text[0], "2 players did not load"), "caption '%s'", shot.text[0]);
    static const char* const q[] = { "MAC, PEER", "Wait for them", "Start without them", "Cancel the start" };
    expect_rows(q, 4);
    CHECK(shot.cursor == 1, "the cursor starts on Wait (%d)", shot.cursor);
    fake.log[0] = '\0';
    CHECK(panel_input(&P, PANEL_B) == PANEL_EV_POLL, "B");
    CHECK(strstr(fake.log, "do 12 2 0;") != 0 && P.screen == PANEL_S_ROOM, "B waits: %s", fake.log);
    CHECK(panel_poll(&P) == 1 && !panel_asking(&P), "asked once while it waits");
    CHECK(row_of("Wait for them") >= 0 && row_of("Start without them") >= 0, "the choices stay on the room screen");
    fake.room.phase = SB_PH_LOADING;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    fake.room.phase = SB_PH_WAITING;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1 && panel_asking(&P), "asked again the next time");
    fake.log[0] = '\0';
    choose("Start without them");
    CHECK(strstr(fake.log, "do 12 1 0;") != 0, "DECIDE go: %s", fake.log);
}

static void test_the_cursor_keeps_its_row(void)
{
    start("rooms: the cursor stays on its row as the room changes, and Back returns to it");
    bm_start(SB_PH_IDLE, 1);
    fake.room.flags &= (uint8_t)~SB_RF_PLAYING;
    fake.room.row[0].flags = SB_M_HOST;
    fake.room.row[1].flags = fake.room.row[2].flags = 0;
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    choose(" P3  PEER");
    CHECK(P.screen == PANEL_S_MEMBER, "PEER's moves");
    press(PANEL_B);
    draw();
    CHECK(!strcmp(shot.rows[shot.cursor].text, " P3  PEER"), "back on PEER's row: '%s'", shot.rows[shot.cursor].text);
    fake.room.row[1].seat = SB_SEAT_NONE;                 /* MAC goes to watch: the rows above move */
    fake.room.row[1].flags = SB_M_DETACHED;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    draw();
    CHECK(!strcmp(shot.rows[shot.cursor].text, " P3  PEER"), "still on PEER's row: '%s'", shot.rows[shot.cursor].text);
    fake.room.row[1].seat = 1;
    fake.room.row[1].flags = 0;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    choose("Start the game");
    fake.room.phase = SB_PH_LOADING;
    fake.room.row[0].flags = SB_M_HOST | SB_M_LOADED;
    fake.room.row[1].flags = fake.room.row[2].flags = SB_M_LOADING;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    draw();
    CHECK(!strcmp(shot.rows[shot.cursor].text, " P1  R11                  READY"),
          "the Start row went: the cursor is on a seat, never on Cancel the start: '%s'", shot.rows[shot.cursor].text);
}

static void test_seats_past_the_game_sit_out(void)
{
    start("rooms: twelve seats; a two-player game's P3-P12 sit out");
    host_room();
    fake.room.seats = 12;
    fake.rooms.room[0].seats = 12;
    fake.room.game = fake.rooms.room[0].game = DH;
    fake.room.used = 2;
    fake_member(1, 1, 0, "MAC");
    fake_member(2, 2, 0, "PEER");
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    int r = row_of(" P3  PEER              SITS OUT");
    CHECK(r >= 0 && shot.rows[r].grey, "P3 sits out, greyed");
    CHECK(row_of(" P12 -                 SITS OUT") < 0, "the empty ones are not rows");
    r = row_of(" P3-P12 sit out in this game");
    CHECK(r >= 0 && shot.rows[r].kind == 0, "they are said once, and the cursor never stops there");
    CHECK(row_of(" P2  MAC") >= 0, "P2 plays");
    CHECK(row_of("Seats 3/12") >= 0, "Seats 3/12");
    fake.room.row[2].flags = SB_M_NO_GAME;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of(" P3  PEER               NO GAME") >= 0, "no disc: NO GAME, not SITS OUT");
}

static void test_owners_are_offered_the_seats(void)
{
    start("rooms: an owner sitting out is offered the game's seat that someone without it holds");
    host_room();
    fake.room.seats = fake.rooms.room[0].seats = 12;
    fake.room.game = fake.rooms.room[0].game = DH;
    fake.room.used = 2;
    fake_member(2, 1, SB_M_NO_GAME, "PEER");
    fake_member(1, 2, 0, "MAC");
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    fake.log[0] = '\0';
    CHECK(choose("Seat MAC in P2") == PANEL_EV_POLL, "offered");
    CHECK(strstr(fake.log, "do 8 1 1;") != 0, "SEAT MAC in P2: %s", fake.log);
    fake.room.row[1].seat = 2;
    fake.room.row[2].seat = 1;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1 && row_of("Seat MAC in P2") < 0, "no offer once seated");
}

static void test_self_into_a_seat_that_sits_out(void)
{
    start("rooms: the host is asked before it drops itself into a seat that sits out; HOST stays on its row");
    host_room();
    fake.room.seats = fake.rooms.room[0].seats = 12;
    fake.room.game = fake.rooms.room[0].game = DH;
    fake.room.used = 2;
    fake_member(1, 1, 0, "MAC");
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    char host_row[40];
    snprintf(host_row, sizeof(host_row), "%-27s%s", " P1  R11", "HOST");
    CHECK(row_of(" + Show every seat") >= 0, "the seats that sit out are behind one row");
    choose(" + Show every seat");
    fake.log[0] = '\0';
    choose(" P9  -                 SITS OUT");
    draw();
    CHECK(P.screen == PANEL_S_CONFIRM && !strcmp(shot.text[0], "Move to P9?"), "asked: '%s'", shot.text[0]);
    CHECK(row_of("P9 sits out: no game for you") >= 0, "and told why");
    press(PANEL_B);
    CHECK(!strstr(fake.log, "do 8") && row_of(host_row) >= 0, "B: still in P1, still the host: %s", fake.log);
    choose(" P9  -                 SITS OUT");
    choose("Move here");
    CHECK(strstr(fake.log, "do 8 8 0;") != 0, "SEAT us in P9: %s", fake.log);
}

static void test_room_invite_prompt(void)
{
    start("rooms: an invite pops up over any screen once; Accept joins (and says so), B declines");
    fake_rooms_on();
    fake.st.lobby = SB_LB_IN;
    fake_peer(2, "PEER", SB_W_MENU, 0);
    fake_game(DH, SB_GAME_HERE | SB_GAME_PLAYABLE, "DIE HARD ARCADE");
    fake_room(3, SB_RF_PRIVATE | SB_RF_INVITED, DH, 2, "PEER", 2);
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(panel_asking(&P), "the invite pops up");
    draw();
    CHECK(!strcmp(shot.text[0], "PEER invites you"), "caption '%s'", shot.text[0]);
    static const char* const a[] = { "To play DIE HARD ARCADE", "Accept", "Decline" };
    expect_rows(a, 3);
    CHECK(shot.cursor == 1, "on Accept");
    fake.log[0] = '\0';
    CHECK(panel_input(&P, PANEL_A) == PANEL_EV_ACCEPTED, "Accept says so (a menu opens the panel)");
    CHECK(strstr(fake.log, "do 5 3 1;") != 0, "ANSWER yes: %s", fake.log);
    CHECK(panel_poll(&P) == 1 && !panel_asking(&P), "the same invite does not pop up twice");
    fake.rooms.room[0].flags = SB_RF_PRIVATE;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    fake.rooms.room[0].flags = SB_RF_PRIVATE | SB_RF_INVITED;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1 && panel_asking(&P), "a new invite pops up again");
    fake.log[0] = '\0';
    press(PANEL_B);
    CHECK(strstr(fake.log, "do 5 3 0;") != 0, "B declines: %s", fake.log);
    char invited[40];
    snprintf(invited, sizeof(invited), "%-24s%s", "   DIE HARD ARCADE", "INVITED");
    CHECK(row_of(room_row("PEER", "0/2 PRIVATE")) == 3 && row_of(invited) == 4, "listed first, as private, inviting us");
    choose(room_row("PEER", "0/2 PRIVATE"));
    static const char* const j[] = { "Game: DIE HARD ARCADE", "Seats 0/2", "Accept the invite", "Decline", "Back" };
    expect_rows(j, 5);
    fake.rooms.room[0].flags = SB_RF_PRIVATE;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    static const char* const k[] = { "Game: DIE HARD ARCADE", "Seats 0/2", "Private: by invite only", "Back" };
    expect_rows(k, 4);
}

static void test_room_invite_from_the_player(void)
{
    start("rooms: Invite to play (a private room with an invite); a room start loads like a pick");
    fake_rooms_on();
    fake.st.lobby = SB_LB_IN;
    fake_peer(1, "MAC", SB_W_MENU, 0);
    CHECK(panel_poll(&P) == 1, "poll");
    choose(counted("Players", 1));
    choose(" MAC   In lobby");
    static const char* const a[] = { "Invite to play", "Back" };
    expect_rows(a, 2);
    fake.log[0] = '\0';
    CHECK(panel_input(&P, PANEL_A) == PANEL_EV_POLL, "invite");
    CHECK(strstr(fake.log, "do 4 1 0;") != 0, "INVITE MAC: %s", fake.log);
    fake_room(1, SB_RF_MINE | SB_RF_HOST | SB_RF_PRIVATE, 0, 8, "R11", 0);
    fake_member(0, 0, SB_M_HOST, "R11");
    fake_member(1, SB_SEAT_INVITED, 0, "MAC");
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(P.screen == PANEL_S_ROOM, "the new room opens");
    CHECK(row_of("Private room") == 2 && row_of("Invited") >= 0 && row_of("    MAC") >= 0, "MAC listed as invited");
    fake.room_ret = 1;
    press(PANEL_B);
    CHECK(P.screen == PANEL_S_LOBBY, "the room opened over the first screen");
    choose(counted("Players", 1));
    CHECK(row_of(" MAC   In lobby         INVITED") >= 0, "the players' list tags the invited");
    choose(" MAC   In lobby         INVITED");
    CHECK(row_of("Invite to play") == 0, "MAC not in the room yet: still listed");
    fake.room_ret = 1;
    panel_input(&P, PANEL_A);
    draw();
    CHECK(P.screen == PANEL_S_MESSAGE && !strcmp(shot.text[1], "Asked MAC to play."), "an old screen is asked: '%s'",
          shot.text[1]);
    press(PANEL_A);
    fake.st.want = DH;
    fake.st.want_flags = 1;
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(panel_loading(&P) == DH, "the room's start: the helper loads it here");
}

static void test_cursor_skips_headings(void)
{
    start("the cursor stops only on rows that do something: headings and status lines are skipped");
    lobby_of_four();
    CHECK(panel_poll(&P) == 1, "poll");
    press(PANEL_UP);                                /* from the first game, over "Your online games" */
    CHECK(P.sel == row_of(" SATIATOR In lobby"), "UP skips the games heading, got %d", P.sel);
    CHECK(panel_poll(&P) == 1 && P.sel == row_of(" SATIATOR In lobby"), "and stays after a rebuild");
    press(PANEL_DOWN);
    CHECK(P.sel == row_of(" DIE HARD ARCADE          1"), "DOWN skips it too, got %d", P.sel);
    fake.st.peer[0].where = SB_W_GONE;
    CHECK(panel_poll(&P) == 1 && P.sel == row_of(" DIE HARD ARCADE          1"), "a row above goes: it follows its row");
    fake.st.peer[0].where = SB_W_IDLE;
    CHECK(panel_poll(&P) == 1, "poll");
    press(PANEL_LEFT);
    CHECK(P.sel == row_of(" MAC      Idle"), "a page up stops on the first player, not the heading, got %d", P.sel);
    draw();
    CHECK(shot.cursor == 2, "the status line and heading stay on screen above it");
    press(PANEL_UP);
    CHECK(P.sel == row_of("Go offline"), "UP from the top wraps to the last row, got %d", P.sel);
    press(PANEL_DOWN);
    CHECK(P.sel == row_of(" MAC      Idle"), "and DOWN from the last wraps to the first");
    press(PANEL_RIGHT);
    CHECK(P.sel == row_of("Go offline"), "a page down lands on the last row that does something");

    start("a room member: the game, privacy and watchers are information, not stops");
    fake_rooms_on();
    fake.st.lobby = SB_LB_IN;
    fake_peer(1, "MAC", SB_W_MENU, 0);
    fake_peer(2, "PEER", SB_W_MENU, 0);
    fake_game(BM, SB_GAME_HERE | SB_GAME_PLAYABLE, "SATURN BOMBERMAN");
    fake_room(1, SB_RF_MINE, BM, 4, "PEER", 2);
    fake_member(2, 0, SB_M_HOST, "PEER");
    fake_member(0, 1, 0, "R11");
    fake_member(1, SB_SEAT_NONE, 0, "MAC");
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    CHECK(P.screen == PANEL_S_ROOM, "the room");
    draw();
    CHECK(!strcmp(shot.rows[shot.cursor].text, " P1 PEER                   HOST"), "opens on the first seat: '%s'",
          shot.rows[shot.cursor].text);
    for (int i = 0; i < 3; i++) press(PANEL_DOWN);
    draw();
    CHECK(!strcmp(shot.rows[shot.cursor].text, "Watch only"), "the watcher line is skipped: '%s'", shot.rows[shot.cursor].text);
    for (int i = 0; i < 12; i++) {
        press(PANEL_UP);
        draw();
        CHECK(strncmp(shot.rows[shot.cursor].text, "Game:", 5) && strcmp(shot.rows[shot.cursor].text, "Public room") &&
              strcmp(shot.rows[shot.cursor].text, "    MAC"), "never on Game:/Public:/a watcher: '%s'",
              shot.rows[shot.cursor].text);
    }
}

static void test_solo_pick_opens_a_room(void)
{
    start("a game picked with nobody to play: a room for it opens and waits; no disc is loaded");
    rooms_lobby();
    fake.rooms.n = 0;
    fake.pick_ret = 1;
    CHECK(panel_poll(&P) == 1, "poll");
    choose(counted("Games", 2));
    static const char* const g[] = { "Your online games", " DIE HARD ARCADE", " SATURN BOMBERMAN",
                                     " Pick one to open a room for it", "Back" };
    expect_rows(g, 5);
    fake.log[0] = '\0';
    CHECK(choose(" DIE HARD ARCADE") == PANEL_EV_POLL, "a pick alone is not a load");
    CHECK(strstr(fake.log, "do 1 0 0;do 6 0 A007FED9;") != 0, "CREATE then GAME: %s", fake.log);
    CHECK(!strstr(fake.log, "pick") && !panel_loading(&P), "no PICK: %s", fake.log);
    fake_room(1, SB_RF_MINE | SB_RF_HOST, DH, 2, "R11", 0)->taken = 1;
    fake_member(0, 0, SB_M_HOST, "R11");
    CHECK(panel_poll(&P) == 1 && P.screen == PANEL_S_ROOM, "the room opens");
    CHECK(row_of("Waiting for players") == 0 && row_of("Game: DIE HARD ARCADE") == 1, "it waits there with the game");
    press(PANEL_B);
    CHECK(P.screen == PANEL_S_LOBBY, "and Back is the rooms, not the games list (screen %d)", P.screen);

    start("with rooms off (an older helper) a pick still loads, as before");
    lobby_of_four();
    CHECK(panel_poll(&P) == 1, "poll");
    fake.pick_ret = 1;
    CHECK(choose(" GUARDIAN HEROES") == PANEL_EV_LOADING, "loads");
}

/* A game disc with no helper: its own calls (join, wait, an address) and the way out, in the panel. */
static void test_offline_calls(void)
{
    static const char* const calls[] = { "Join a waiting player", "Wait for a player", "Call 10.0.0.22" };
    start("no helper: the disc's own calls and the Satiator row");
    host.exit_row = "Back to the Satiator menu";
    host.offline_rows = calls;
    host.n_offline_rows = 3;
    panel_init(&P, &host);
    panel_busy(&P, "Calling the helper...");
    draw();
    CHECK(P.screen == PANEL_S_BUSY && !strcmp(shot.text[0], "Calling the helper...") && shot.ww == 240,
          "connecting is the progress box: '%s'", shot.text[0]);
    panel_busy(&P, "Calling again... (B: stop)");
    draw();
    CHECK(!strcmp(shot.text[0], "Calling again... (B: stop)"), "the retry says so: '%s'", shot.text[0]);
    panel_busy(&P, "Starting DIE HARD ARCADE with R11");
    draw();
    CHECK(shot.n_text == 2 && !strcmp(shot.text[0], "Starting DIE HARD ARCADE with") &&
          shot.text_colour[0] == PANEL_CAPTION && !strcmp(shot.text[1], "R11") && shot.text_colour[1] == PANEL_INK,
          "a long caption breaks at a space under the bar: '%s' / '%s'", shot.text[0], shot.text[1]);
    for (int i = 0; i < shot.n_text; i++)
        CHECK(strlen(shot.text[i]) <= 29, "inside the 240-pixel box: '%s'", shot.text[i]);
    panel_busy(&P, "Starting SATURN BOMBERMAN with BOT2");
    draw();
    CHECK(shot.n_text == 2 && !strcmp(shot.text[0], "Starting SATURN BOMBERMAN") && !strcmp(shot.text[1], "with BOT2"),
          "past 29 the break moves back a word: '%s' / '%s'", shot.text[0], shot.text[1]);
    panel_busy(&P, "Starting SATURN BOMBERMAN with 2 PLAYERS");
    draw();
    CHECK(shot.n_text == 2 && !strcmp(shot.text[1], "with 2 PLAYERS"), "a lockstep start keeps its whole caption: '%s'",
          shot.text[1]);
    panel_busy(&P, "Calling the helper...");
    draw();
    CHECK(shot.n_text == 1, "a short caption is one line");
    panel_busy(&P, 0);
    panel_set_online(&P, 0, "No helper answered on 7926", 0);
    static const char* const want[] = { "No helper answered on 7926", "Call the helper again", "Join a waiting player",
                                        "Wait for a player", "Call 10.0.0.22", "Back to the Satiator menu" };
    expect_rows(want, 6);
    CHECK(!strcmp(shot.rows[shot.cursor].text, "Call the helper again"), "the cursor starts on the helper: '%s'",
          shot.rows[shot.cursor].text);
    CHECK(choose("Wait for a player") == PANEL_EV_OFFLINE && P.offline_pick == 1, "wait: pick %d", P.offline_pick);
    CHECK(choose("Call 10.0.0.22") == PANEL_EV_OFFLINE && P.offline_pick == 2, "an address: pick %d", P.offline_pick);
    CHECK(choose("Back to the Satiator menu") == PANEL_EV_EXIT, "the way out");
    panel_busy(&P, "Waiting for a call...");
    panel_busy(&P, 0);
    panel_message(&P, "Online", "No call: NO CARRIER");
    draw();
    CHECK(P.screen == PANEL_S_MESSAGE && !strcmp(shot.text[0], "Online"), "a failed call is a message box");
    press(PANEL_A);
    CHECK(P.screen == PANEL_S_LOBBY && row_of("Wait for a player") >= 0, "then the calls again");
    panel_set_online(&P, 1, 0, "R11");
    lobby_of_four();
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of("Join a waiting player") < 0 && row_of("Call the helper again") < 0, "online: no offline calls");

    start("a name asked for at boot: the panel's own editor over the lobby");
    host.can_rename = 2;
    panel_init(&P, &host);
    panel_set_online(&P, 1, 0, "");
    panel_rename(&P);
    CHECK(P.screen == PANEL_S_NAME && row_of("   _") >= 0, "the editor opens on an empty name");
    press(PANEL_DOWN);
    CHECK(panel_input(&P, PANEL_A) == PANEL_EV_NAMED && !strcmp(panel_name(&P), "A"), "named: '%s'", panel_name(&P));
    CHECK(P.screen == PANEL_S_LOBBY, "back on the lobby");
    host.can_rename = 0;
}

static void test_game_disc_host(void)
{
    start("a game disc's panel: Back to lobby (when the helper has the lobby disc) and Change your name");
    host.back_to_lobby = host.can_rename = 1;
    panel_init(&P, &host);
    panel_set_online(&P, 1, 0, "R11");
    lobby_of_four();
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of("Load the lobby disc") < 0, "no lobby disc on this helper: no row");
    CHECK(choose("Change your name") == PANEL_EV_RENAME, "rename is the program's");
    sbc_helper_caps |= SB_CAP_LOBBY_DISC;
    CHECK(panel_poll(&P) == 1, "poll");
    fake.pick_ret = -1;
    fake.log[0] = '\0';
    choose("Load the lobby disc");
    CHECK(strstr(fake.log, "pick FFFFFFFF;") != 0 && P.screen == PANEL_S_MESSAGE, "refused: said: %s", fake.log);
    press(PANEL_A);
    fake.pick_ret = 1;
    CHECK(choose("Load the lobby disc") == PANEL_EV_LOADING && panel_loading(&P) == SB_PICK_LOBBY, "the helper loads it");
    draw();
    CHECK(!strcmp(shot.text[0], "Loading the lobby"), "busy '%s'", shot.text[0]);
}

static void test_news(void)
{
    start("rooms: what happened is a line on the room screen, never a box to dismiss; the latest one wins");
    bm_start(SB_PH_IDLE, 0);
    fake.room.flags &= (uint8_t)~SB_RF_PLAYING;
    fake.st.want = 0;
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    CHECK(row_of("Host: MAC") == 0, "the status first");
    fake.room.news_seq = 3;
    strcpy(fake.room.news, "MAC ended the game - back to the room");
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    draw();
    CHECK(P.screen == PANEL_S_ROOM, "no box: screen %d", P.screen);
    CHECK(row_of("MAC ended the game - back to") == 0 && row_of(" the room") == 1, "the news in place of the status");
    CHECK(row_of("Host: MAC") < 0, "for as long as the helper says it");
    fake.room.news_seq = 4;
    strcpy(fake.room.news, "MAC left - PEER is host now");
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of("MAC left - PEER is host now") == 0 && row_of(" the room") < 0, "the next one replaces it");
    CHECK(P.screen == PANEL_S_ROOM, "no key needed");
    fake_room(5, SB_RF_INVITED, DH, 12, "PEER", 2);
    CHECK(panel_poll(&P) == 1 && panel_asking(&P), "an invite still asks");
    draw();
    CHECK(row_of("You'll leave MAC's room") >= 0, "the invite says we leave our room");
    press(PANEL_B);
    CHECK(P.screen == PANEL_S_ROOM, "B declines, back in the room");
    fake.room.news_seq = 0;
    fake.room.news[0] = '\0';
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of("Host: MAC") == 0, "the news lapsed: the status again");

    start("rooms: the news shows on the lobby screen too, once out of the room");
    rooms_lobby();
    fake.room.news_seq = 7;
    strcpy(fake.room.news, "MAC removed you from the room");
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(P.screen == PANEL_S_LOBBY && row_of("MAC removed you from the room") == 0, "the lobby's first row");
    fake.st.lobby = SB_LB_OFFLINE;
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of("Offline. Go online to play") == 0, "offline says so instead");

    start("rooms: a host is told it leaves its own room");
    bm_start(SB_PH_IDLE, 1);
    fake.room.flags &= (uint8_t)~SB_RF_PLAYING;
    CHECK(panel_poll(&P) == 1, "poll");
    fake_room(5, SB_RF_INVITED, DH, 12, "PEER", 2);
    CHECK(panel_poll(&P) == 1 && panel_asking(&P), "invited");
    CHECK(row_of("You'll leave your room") >= 0, "our own room is 'your room'");
}

static void test_playing_without_us(void)
{
    start("rooms: the game plays on without this console: who is still in it, how long, and End for the host");
    bm_start(SB_PH_PLAYING, 1);
    fake.room.row[0].flags = SB_M_HOST;
    fake.room.row[1].flags = fake.room.row[2].flags = 0;
    fake.st.peer[0].where = SB_W_WITH_ME;
    sbc_room_secs = 140;
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    CHECK(row_of("Playing SATURN BOMBERMAN") == 0, "the status");
    CHECK(row_of("Waiting for MAC") == 1 && row_of(" to come back (140 s)") == 2, "who it waits for, and how long");
    CHECK(row_of("Start the game") < 0, "no Start while it plays");
    fake.log[0] = '\0';
    choose("End the game for everyone");
    draw();
    CHECK(P.screen == PANEL_S_CONFIRM && !strcmp(shot.rows[shot.cursor].text, "Cancel"), "asked, on Cancel");
    choose("End the game");
    CHECK(strstr(fake.log, "do 13 0 0;") != 0, "END: %s", fake.log);

    start("rooms: a member never gets End");
    bm_start(SB_PH_PLAYING, 0);
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    CHECK(row_of("End the game for everyone") < 0, "the host's");
}

static void test_status_stays_in_view(void)
{
    start("a member's long room: a page up to the first seat brings the start's status back into view");
    bm_start(SB_PH_LOADING, 0);
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    choose(" + 9 open seats");
    for (int i = 0; i < 30; i++) press(PANEL_RIGHT);
    draw();
    CHECK(P.top > 0, "scrolled (top %d)", P.top);
    press(PANEL_LEFT);
    press(PANEL_LEFT);
    draw();
    CHECK(!strncmp(shot.rows[shot.cursor].text, " P1", 3) && !strncmp(shot.rows[0].text, "Starting", 8) && P.top <= 1,
          "on P1, the status on screen (top %d): '%s'", P.top, shot.rows[0].text);
}

static void test_reset_hints(void)
{
    start("rooms: a start and its load say how to come back");
    bm_start(SB_PH_LOADING, 0);
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    CHECK(row_of("To come back: press Reset") >= 0, "a Saturn: the start's rows");
    sbc_helper_caps |= SB_CAP_LAUNCH;
    CHECK(panel_poll(&P) == 1 && row_of("To come back: OSD > Reset") >= 0, "a MiSTer: the OSD's Reset");
    fake.st.want_flags = 1;
    CHECK(panel_poll(&P) == 1 && panel_loading(&P) == BM, "loading");
    draw();
    CHECK(shot.n_text == 2 && !strcmp(shot.text[1], "To come back: OSD > Reset"), "the load box: '%s'", shot.text[1]);
}

static void test_leave_and_name(void)
{
    start("rooms: a host with players is asked before leaving; the lobby then opens on Create");
    bm_start(SB_PH_IDLE, 1);
    fake.room.flags &= (uint8_t)~SB_RF_PLAYING;
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    fake.log[0] = '\0';
    choose("Leave the room");
    draw();
    CHECK(P.screen == PANEL_S_CONFIRM && !strcmp(shot.text[0], "Leave your room?"), "asked: '%s'", shot.text[0]);
    CHECK(row_of("Another player becomes the host") >= 0, "and that someone else hosts");
    choose("Leave the room");
    CHECK(strstr(fake.log, "do 3 0 0;") != 0 && P.screen == PANEL_S_LOBBY, "LEAVE: %s", fake.log);
    fake.rooms.n = 0;
    fake.room.handle = 0;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    draw();
    CHECK(!strcmp(shot.rows[shot.cursor].text, "Create a room"), "on Create: '%s'", shot.rows[shot.cursor].text);

    start("the lobby opens on our room when we are in one");
    rooms_lobby();
    fake.rooms.room[0].flags = SB_RF_MINE;
    fake.room.handle = 1;
    fake_rooms_changed();
    P.opening = 0;
    CHECK(panel_poll(&P) == 1, "poll");
    while (P.screen != PANEL_S_LOBBY) press(PANEL_B);
    panel_init(&P, &host);
    panel_set_online(&P, 1, 0, "R11");
    P.opening = 0;
    CHECK(panel_poll(&P) == 1, "poll");
    draw();
    CHECK(!strcmp(shot.rows[shot.cursor].text, room_row("PEER", "1/8 PUBLIC")), "on our room: '%s'",
          shot.rows[shot.cursor].text);

    start("the panel's own name editor (the lobby disc)");
    host.can_rename = 2;
    host.footer = "v1122";
    panel_init(&P, &host);
    panel_set_online(&P, 1, 0, "R11");
    lobby_of_four();
    CHECK(panel_poll(&P) == 1, "poll");
    draw();
    CHECK(!strcmp(shot.text[1], "A: OK") && !strcmp(shot.text[2], "v1122"), "hints then the version: '%s' '%s'",
          shot.text[1], shot.text[2]);
    CHECK(choose("Change your name") == PANEL_EV_NONE && P.screen == PANEL_S_NAME, "the editor opens");
    CHECK(row_of("   R11_") >= 0 && row_of("      ^") >= 0, "the name and its caret");
    press(PANEL_UP);                                    /* A blank becomes '-', the last letter */
    press(PANEL_DOWN);
    press(PANEL_DOWN);
    CHECK(row_of("   R11A") >= 0, "letters: '%s'", P.edit);
    press(PANEL_LEFT);
    press(PANEL_DOWN);
    CHECK(!strcmp(P.edit, "R12A"), "the one under the caret: '%s'", P.edit);
    CHECK(panel_input(&P, PANEL_A) == PANEL_EV_NAMED && !strcmp(panel_name(&P), "R12A"), "done: '%s'", panel_name(&P));
    CHECK(P.screen == PANEL_S_LOBBY, "back in the lobby");
    choose("Change your name");
    press(PANEL_DOWN);
    CHECK(panel_input(&P, PANEL_B) == PANEL_EV_NONE && P.screen == PANEL_S_LOBBY, "B: no change");
    choose("Change your name");                         /* R11: a letter after it, taken away again */
    press(PANEL_DOWN);
    press(PANEL_UP);
    CHECK(panel_input(&P, PANEL_START) == PANEL_EV_NAMED && !strcmp(panel_name(&P), "R11"), "no blank kept: '%s'",
          panel_name(&P));
    host.can_rename = 0;
    host.footer = "SATURN ONLINE";
}

static void test_round4_cursors_and_words(void)
{
    start("round 4: a member who leaves while the host is on their moves: Back lands on a harmless row");
    bm_start(SB_PH_IDLE, 1);
    fake.room.flags &= (uint8_t)~SB_RF_PLAYING;
    fake.room.row[0].flags = SB_M_HOST;
    fake.room.row[1].flags = fake.room.row[2].flags = 0;
    fake.st.want = 0;
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    choose(" P3  PEER");
    CHECK(P.screen == PANEL_S_MEMBER, "PEER's moves");
    fake.room.n = 2;                                     /* PEER leaves: every row below P2 moves up */
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    press(PANEL_B);
    draw();
    CHECK(P.screen == PANEL_S_ROOM && !strncmp(shot.rows[shot.cursor].text, " P1  R11", 8),
          "the row went: the first harmless row, not what took its place: '%s'", shot.rows[shot.cursor].text);

    start("round 4: Cancel on the host's own sit-out goes back to the room, not to the seat menu");
    host_room();
    fake.room.seats = fake.rooms.room[0].seats = 12;
    fake.room.game = fake.rooms.room[0].game = DH;
    fake.room.used = 2;
    fake_member(1, 1, 0, "MAC");
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    char host_row[40];
    snprintf(host_row, sizeof(host_row), "%-27s%s", " P1  R11", "HOST");
    choose(host_row);
    CHECK(P.screen == PANEL_S_MEMBER, "our own moves");
    choose("Sit out this game");
    CHECK(P.screen == PANEL_S_CONFIRM, "asked");
    fake.log[0] = '\0';
    choose("Cancel");
    draw();
    CHECK(P.screen == PANEL_S_ROOM && !strstr(fake.log, "do 8"), "Cancel: the room, nothing sent (screen %d)", P.screen);
    CHECK(!strcmp(shot.rows[shot.cursor].text, host_row), "on our row: '%s'", shot.rows[shot.cursor].text);

    start("round 4: a guest without a seat takes one with one press");
    bm_start(SB_PH_IDLE, 0);
    fake.room.flags &= (uint8_t)~SB_RF_PLAYING;
    fake.st.want = 0;
    fake.room.n = 1;                                     /* MAC hosts in P1; we watch */
    fake_member(0, SB_SEAT_NONE, SB_M_DETACHED, "R11");
    fake.room.my_seat = SB_SEAT_NONE;
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    CHECK(row_of(" + Take a seat (11 open)") >= 0 && row_of(" + Show every seat") >= 0, "take one, or see them all");
    fake.log[0] = '\0';
    CHECK(choose(" + Take a seat (11 open)") == PANEL_EV_POLL, "one press");
    CHECK(strstr(fake.log, "do 8 1 0;") != 0 && P.screen == PANEL_S_ROOM, "the first open seat: %s", fake.log);

    start("round 4: the invite list puts free players first, and says when everyone is already in");
    host_room();
    fake_peer(3, "BUSY", SB_W_WITH_OTHER, DH);
    fake_peer(4, "FREE", SB_W_MENU, 0);
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    choose("Invite a player");
    static const char* const inv[] = { "Invite a player", " MAC          In lobby", " PEER         In lobby",
                                       " FREE         In lobby", " BUSY         Playing DIE HARD ", "Back" };
    expect_rows(inv, 6);
    press(PANEL_B);
    fake.st.n = 2;
    fake_member(1, 1, 0, "MAC");
    fake_member(2, 2, 0, "PEER");
    CHECK(panel_poll(&P) == 1, "poll");
    choose("Invite a player");
    CHECK(row_of(" Everyone here is in your room") >= 0 && row_of(" Nobody else here yet") < 0, "everyone's in");

    start("round 4: the game picker keeps title order whoever has what, and opens on its first game");
    host_room();
    fake.games.n = 0;
    fake_game(BM, SB_GAME_HERE | SB_GAME_PLAYABLE, "SATURN BOMBERMAN");    /* the helper's order: playable first */
    fake_game(DH, SB_GAME_HERE, "DIE HARD ARCADE");
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    choose("Game: none yet");
    static const char* const g[] = { "The room's game", "  DIE HARD ARCADE", "  SATURN BOMBERMAN",
                                     " Grey: not everyone has it", "Back" };
    expect_rows(g, 5);
    CHECK(shot.cursor == 1 && shot.rows[1].grey && !shot.rows[2].grey, "on the first title, DIE HARD greyed");
    panel_message(&P, "Online", "That seat is taken.");
    draw();
    CHECK(shot.n_text > 0 && !strcmp(shot.text[shot.n_text - 1], "A: OK"), "a box says its button");

    start("round 4: offline, the lobby lists nobody and no rooms");
    rooms_lobby();
    fake.st.lobby = SB_LB_OFFLINE;
    CHECK(panel_poll(&P) == 1, "poll");
    static const char* const off[] = { "Offline. Go online to play", "Go online" };
    expect_rows(off, 2);
}


static void idle_bm_room(int hosting)
{
    bm_start(SB_PH_IDLE, hosting);
    fake.room.flags &= (uint8_t)~SB_RF_PLAYING;
    fake.room.row[0].flags = SB_M_HOST;
    fake.room.row[1].flags = fake.room.row[2].flags = 0;
    fake.room.used = 8;
    fake.st.want = 0;
}

static const char* at_cursor(void) { draw(); return shot.cursor >= 0 ? shot.rows[shot.cursor].text : "(none)"; }

static void test_round5_cursors_and_rows(void)
{
    start("round 5: after a swap the host's cursor is on the player it moved");
    idle_bm_room(1);
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    choose(" P3  PEER");
    fake.log[0] = '\0';
    choose("Move to P2 (swap with MAC)");
    CHECK(strstr(fake.log, "do 8 1 2;") != 0, "SEAT P2 for PEER: %s", fake.log);
    CHECK(panel_poll(&P) == 1, "poll before the helper moved them");
    CHECK(!strcmp(at_cursor(), " P3  PEER"), "on PEER still: '%s'", at_cursor());
    fake.room.row[1].seat = 2;                           /* the helper's swap: MAC to P3, PEER to P2 */
    fake.room.row[2].seat = 1;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(!strcmp(at_cursor(), " P2  PEER"), "on PEER in P2, not on MAC: '%s'", at_cursor());
    fake.room.row[1].seat = 1;                           /* the next change follows nobody */
    fake.room.row[2].seat = 2;
    fake_rooms_changed();
    press(PANEL_DOWN);
    press(PANEL_UP);
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(!strcmp(at_cursor(), " P2  MAC"), "a press ends the follow: the row stays: '%s'", at_cursor());

    start("round 5: a guest moved by the host keeps its cursor on its own row");
    idle_bm_room(0);
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    cursor_to(" P2  R11");
    fake.room.row[1].seat = 4;                           /* we (idx 0) go to P5 */
    fake.room.my_seat = 4;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(!strcmp(at_cursor(), " P5  R11"), "followed us: '%s'", at_cursor());
    cursor_to(" P3  PEER");
    fake.room.row[2].seat = 6;                           /* someone else moves: the cursor stays on P3's row */
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(!strncmp(at_cursor(), " P5", 3) || !strncmp(at_cursor(), " + ", 3) || !strncmp(at_cursor(), " P7", 3),
          "a guest's cursor stays near where it was, not on P1: '%s'", at_cursor());
    CHECK(strncmp(at_cursor(), " P1", 3), "not P1: '%s'", at_cursor());

    start("round 5: a guest who takes a seat with one press: the cursor goes with them");
    idle_bm_room(0);
    fake.room.n = 1;
    fake_member(0, SB_SEAT_NONE, SB_M_DETACHED, "R11");
    fake_member(2, 2, 0, "PEER");
    fake.room.my_seat = SB_SEAT_NONE;
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    choose(" + Take a seat (6 open)");
    fake.room.row[1].seat = 1;
    fake.room.row[1].flags = 0;
    fake.room.my_seat = 1;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(!strcmp(at_cursor(), " P2  R11"), "on our new seat, not P1 or PEER: '%s'", at_cursor());

    start("round 5: the host's Start greys out under the cursor: a harmless row, not the game or Leave");
    host_room();
    fake.room.game = fake.rooms.room[0].game = DH;
    fake_member(1, 1, 0, "MAC");
    fake_member(2, 2, 0, "PEER");
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    cursor_to("Start the game");
    fake.room.n = 1;                                     /* both leave: alone, Start is a grey line, Leave slides up */
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(!strncmp(at_cursor(), " P1", 3), "on our own seat: '%s'", at_cursor());

    start("round 5: a host alone with a game picked still cannot start");
    host_room();
    fake.room.game = fake.rooms.room[0].game = DH;
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    CHECK(row_of("Start the game") >= 0 && shot.rows[row_of("Start the game")].grey, "alone: greyed");
    CHECK(!strstr(shot.text[1], "START"), "no START hint alone: '%s'", shot.text[1]);

    start("round 5: a long room keeps its status line on screen however far down the cursor goes");
    idle_bm_room(1);
    fake.room.used = 8;
    for (int i = 3; i < 9; i++) {
        char nm[8];
        snprintf(nm, sizeof(nm), "BOT%d", i);
        fake_member((uint8_t)i, (uint8_t)i, 0, nm);
    }
    fake_member(20, SB_SEAT_INVITED, 0, "INV1");
    fake_member(21, SB_SEAT_INVITED, 0, "INV2");
    fake_member(22, SB_SEAT_INVITED, 0, "INV3");
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    choose(" + Show every seat");
    for (int n = 0; n < PANEL_MAX_ROWS && strcmp(at_cursor(), "Back"); n++) press(PANEL_DOWN);
    draw();
    CHECK(P.n > PANEL_LIST_ROWS && P.top > 0, "the room is longer than the screen (%d rows, top %d)", P.n, P.top);
    CHECK(!strcmp(shot.rows[0].text, "You are the host") && !strcmp(shot.rows[shot.cursor].text, "Back"),
          "the status line stays at the top: '%s', cursor '%s'", shot.rows[0].text, shot.rows[shot.cursor].text);
    CHECK(shot.n_rows == PANEL_LIST_ROWS, "a full screen (%d rows)", shot.n_rows);
    press(PANEL_DOWN);                                   /* wraps to the first stop */
    draw();
    CHECK(P.top <= 1 && !strcmp(shot.rows[0].text, "You are the host"), "wrapped: the status once (top %d)", P.top);
    CHECK(shot.n_rows < 2 || strcmp(shot.rows[1].text, "You are the host"), "not twice");
}

static void test_round6(void)
{
    start("round 6: an offline console gets no invite; the next host is marked");
    fake_rooms_on();
    fake.st.lobby = SB_LB_OFFLINE;
    fake_peer(2, "PEER", SB_W_MENU, 0);
    fake_game(DH, SB_GAME_HERE | SB_GAME_PLAYABLE, "DIE HARD ARCADE");
    fake_room(3, SB_RF_PRIVATE | SB_RF_INVITED, DH, 2, "PEER", 2);
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(!panel_asking(&P), "offline: no invite pops up");
    fake.st.lobby = SB_LB_IN;
    CHECK(panel_poll(&P) == 1 && panel_asking(&P), "online again: it does");
    press(PANEL_B);

    start("round 6: the next host is marked");
    fake_rooms_on();
    fake.st.lobby = SB_LB_IN;
    fake_peer(2, "PEER", SB_W_MENU, 0);
    fake_peer(3, "MAC", SB_W_MENU, 0);
    fake_game(BM, SB_GAME_HERE | SB_GAME_PLAYABLE, "SATURN BOMBERMAN");
    fake_room(1, SB_RF_MINE | SB_RF_HOST, BM, 8, "R11", 0);
    fake.room.handle = 1;
    fake.room.flags = SB_RF_MINE | SB_RF_HOST;
    fake.room.game = BM;
    fake.room.seats = 8;
    fake.room.host = 0;
    fake.room.next = 3;
    fake_member(0, 0, SB_M_HOST, "R11");
    fake_member(3, 1, 0, "MAC");
    fake_member(2, 2, 0, "PEER");
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of(" P2 MAC               NEXT HOST") >= 0 && row_of(" P3 PEER") >= 0, "MAC, joined first, is marked");
}


static void test_rooms_first(void)
{
    start("rooms first: Create, then the rooms (public or private), then Players, Games, Link test and More");
    host.can_rename = 2;
    panel_init(&P, &host);
    panel_set_online(&P, 1, 0, "R11");
    rooms_lobby();
    fake.st.peer[0].game = DH;                           /* MAC is on Die Hard */
    fake_game(LT, SB_GAME_HERE | SB_GAME_PLAYABLE, "LINK TEST");
    sb_room_entry_t* e = fake_room(2, SB_RF_PRIVATE, DH, 12, "MAC", 1);
    e->idx[e->n_idx++] = 1;
    e->members = e->taken = 1;
    CHECK(panel_poll(&P) == 1, "poll");
    const char* const want[] = {
        "In the lobby",
        "Create a room",
        counted("Rooms", 2),
        room_row("PEER", "1/8 PUBLIC"),
        "   SATURN BOMBERMAN",
        room_row("MAC", "1/12 PRIVATE"),
        "   DIE HARD ARCADE",
        counted("Players", 2),
        counted("Games", 2),
        "Link test (no players needed)",
        "More: your name, go offline",
    };
    expect_rows(want, 11);
    CHECK(!strcmp(at_cursor(), "Create a room"), "on Create: '%s'", at_cursor());
    CHECK(row_of("Go offline") < 0 && row_of("Change your name") < 0, "settings are under More");
    CHECK(!strcmp(shot.text[0], "Online - R11"), "caption '%s'", shot.text[0]);

    fake_peer(3, "BOT3", SB_W_MENU, 0);                  /* the counts follow the helper, poll by poll */
    fake_game(GH, SB_GAME_HERE | SB_GAME_PLAYABLE, "GUARDIAN HEROES");
    fake_room(4, 0, GH, 12, "BOT3", 3)->taken = 1;
    fake.games.gen = ++fake.st.games_gen;
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of(counted("Rooms", 3)) == 2 && row_of(counted("Players", 3)) >= 0 && row_of(counted("Games", 3)) >= 0, "counts up");
    CHECK(!strcmp(at_cursor(), "Create a room"), "the cursor stays: '%s'", at_cursor());
    fake.st.n--;
    fake.games.n--;
    fake.rooms.n--;
    fake_rooms_changed();
    fake.games.gen = ++fake.st.games_gen;
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of(counted("Rooms", 2)) == 2 && row_of(counted("Players", 2)) >= 0 && row_of(counted("Games", 2)) >= 0, "and down");
    choose(counted("Games", 2));
    CHECK(P.screen == PANEL_S_GAMES, "the games' screen");
    static const char* const g[] = { "Your online games", " DIE HARD ARCADE        1 on it", " SATURN BOMBERMAN",
                                     " Pick one to open a room for it", "Back" };
    expect_rows(g, 5);
    CHECK(!strcmp(shot.text[0], "Online - games"), "caption '%s'", shot.text[0]);
    press(PANEL_B);
    CHECK(P.screen == PANEL_S_LOBBY && !strcmp(at_cursor(), counted("Games", 2)), "Back: on Games: '%s'", at_cursor());

    fake.pick_ret = 1;
    fake.log[0] = '\0';
    CHECK(choose("Link test (no players needed)") == PANEL_EV_LOADING, "the link test loads, alone");
    CHECK(strstr(fake.log, "pick 4C4E4B54;") != 0 && !strstr(fake.log, "do 1 "), "PICK, no room: %s", fake.log);
    panel_busy(&P, 0);

    choose("More: your name, go offline");
    static const char* const m[] = { "Change your name", "Go offline", "Back" };
    expect_rows(m, 3);
    CHECK(!strcmp(at_cursor(), "Change your name"), "never on Go offline: '%s'", at_cursor());
    fake.log[0] = '\0';
    choose("Go offline");
    CHECK(P.screen == PANEL_S_CONFIRM && !strcmp(at_cursor(), "Cancel"), "asked, on Cancel");
    choose("Go offline");
    CHECK(strstr(fake.log, "online 0;") != 0 && P.screen == PANEL_S_LOBBY, "ONLINE 0, on the first screen: %s", fake.log);
    fake.st.lobby = SB_LB_OFFLINE;
    CHECK(panel_poll(&P) == 1, "poll");
    static const char* const off[] = { "Offline. Go online to play", "Go online", "More: your name" };
    expect_rows(off, 3);
    CHECK(!strcmp(at_cursor(), "Go online"), "on Go online: '%s'", at_cursor());
    fake.log[0] = '\0';
    choose("Go online");
    CHECK(strstr(fake.log, "online 1;") != 0, "ONLINE 1: %s", fake.log);
    fake.st.lobby = SB_LB_IN;
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(!strcmp(at_cursor(), "Create a room"), "online again: on Create: '%s'", at_cursor());

    start("rooms first: left the lobby for being idle: the cursor goes to Go online, not to More");
    rooms_lobby();
    host.can_rename = 2;
    CHECK(panel_poll(&P) == 1, "poll");
    cursor_to(counted("Games", 2));
    fake.st.lobby = SB_LB_IDLE_LEFT;
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of("Left the lobby: idle") == 0 && !strcmp(at_cursor(), "Go online"), "on Go online: '%s'", at_cursor());
    host.can_rename = 0;

    start("rooms first: our room heads the list, whatever the helper's order");
    rooms_lobby();
    fake_room(2, SB_RF_MINE, DH, 12, "R11", 0)->taken = 1;
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    press(PANEL_B);
    CHECK(row_of(room_row("R11", "1/12 PUBLIC")) == 2 && row_of(room_row("PEER", "1/8 PUBLIC")) == 4, "ours, then PEER's");
    CHECK(!strcmp(at_cursor(), room_row("R11", "1/12 PUBLIC")), "on ours: '%s'", at_cursor());

    start("rooms first: the helper puts us online by itself (the page): the cursor is on Create, not a setting");
    rooms_lobby();
    CHECK(panel_poll(&P) == 1, "poll");
    choose("More: go offline");
    choose("Go offline");
    choose("Go offline");
    fake.st.lobby = SB_LB_OFFLINE;
    CHECK(panel_poll(&P) == 1 && !strcmp(at_cursor(), "Go online"), "offline: on Go online");
    fake.st.lobby = SB_LB_IN;
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(!strcmp(at_cursor(), "Create a room"), "online: on Create: '%s'", at_cursor());

    start("legacy lobby: online again from outside the panel: the cursor is not on Go offline");
    lobby_of_four();
    CHECK(panel_poll(&P) == 1, "poll");
    choose("Go offline");
    choose("Go offline");
    fake.st.lobby = SB_LB_OFFLINE;
    CHECK(panel_poll(&P) == 1 && !strcmp(at_cursor(), "Go online"), "offline: on Go online");
    fake.st.lobby = SB_LB_IN;
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(strcmp(at_cursor(), "Go offline"), "not on Go offline: '%s'", at_cursor());
    host.can_rename = 0;
}

static void test_rooms_first_room_and_games(void)
{
    start("Create a room: it opens on its Game row, so the game is picked inside");
    rooms_lobby();
    fake.rooms.n = 0;
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of(counted("Rooms", 0)) == 2 && row_of(" None yet") == 3 && shot.rows[3].grey, "no rooms: (0), said, greyed");
    fake.log[0] = '\0';
    choose("Create a room");
    CHECK(strstr(fake.log, "do 1 0 0;") != 0, "CREATE: %s", fake.log);
    fake_room(1, SB_RF_MINE | SB_RF_HOST, 0, 12, "R11", 0)->taken = 1;
    fake_member(0, 0, SB_M_HOST, "R11");
    CHECK(panel_poll(&P) == 1 && P.screen == PANEL_S_ROOM, "the room opens");
    CHECK(!strcmp(at_cursor(), "Game: none yet"), "on the Game row: '%s'", at_cursor());
    CHECK(panel_poll(&P) == 1 && !strcmp(at_cursor(), "Game: none yet"), "and stays there");
    choose("Game: none yet");
    fake.log[0] = '\0';
    choose("  DIE HARD ARCADE");
    CHECK(strstr(fake.log, "do 6 0 A007FED9;") != 0 && P.screen == PANEL_S_ROOM, "GAME: %s", fake.log);

    start("in a room, Games is the room's picker for the host; the room opens after a pick");
    host_room();
    fake_game(LT, SB_GAME_HERE | SB_GAME_PLAYABLE, "LINK TEST");
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    press(PANEL_B);
    choose(counted("Games", 2));
    static const char* const g[] = { "Pick the room's game", " DIE HARD ARCADE", " SATURN BOMBERMAN",
                                     " Grey: not everyone has it", "Back" };
    expect_rows(g, 5);
    CHECK(shot.rows[2].grey && !shot.rows[1].grey, "grey: not everyone has it");
    fake.log[0] = '\0';
    choose(" DIE HARD ARCADE");
    CHECK(strstr(fake.log, "do 6 0 A007FED9;") != 0 && P.screen == PANEL_S_ROOM, "GAME, the room: %s", fake.log);
    choose("Game: none yet");
    CHECK(row_of("  LINK TEST") < 0, "the link test is never a room's game");
    press(PANEL_B);
    press(PANEL_B);
    CHECK(row_of("Link test (no players needed)") >= 0, "it has its own row, in a room too");
    fake_member(1, 1, 0, "MAC");
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    choose(counted("Players", 2));
    choose(" MAC   In R11's room");
    static const char* const a[] = { "In your room", "Back" };
    expect_rows(a, 2);

    start("in a room, a guest's Games is information");
    idle_bm_room(0);
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    press(PANEL_B);
    choose(counted("Games", 1));
    CHECK(row_of("Games in this room") == 0 && row_of("> SATURN BOMBERMAN") == 1, "the room's game marked");
    CHECK(!strcmp(at_cursor(), "Back"), "nothing to pick: '%s'", at_cursor());
}

static void test_rooms_first_partner(void)
{
    start("rooms first: a 1:1 ask (an older client): Games is the pair's list, unplayable games greyed");
    rooms_lobby();
    fake.rooms.n = 0;
    fake.st.partner = 1;
    fake.st.peer[0].i_ready = SB_R_PARTNER;
    fake.games.n = 0;
    fake_game(DH, SB_GAME_HERE | SB_GAME_THEIRS | SB_GAME_PLAYABLE, "DIE HARD ARCADE");
    fake_game(BM, SB_GAME_HERE, "SATURN BOMBERMAN");
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of("Pick a game with MAC") == 0, "the status says so");
    choose(counted("Games with MAC", 1));
    static const char* const g[] = { "Games with MAC", "  DIE HARD ARCADE", " They don't have it:", "  SATURN BOMBERMAN", "Back" };
    expect_rows(g, 5);
    fake.pick_ret = 1;
    fake.log[0] = '\0';
    CHECK(choose("  DIE HARD ARCADE") == PANEL_EV_LOADING && strstr(fake.log, "pick A007FED9;"), "the pair's pick: %s", fake.log);
}

static const char* lt_missing(void* u, uint32_t id) { (void)u; return id == LT ? "No link test here." : 0; }

static void test_link_test_row(void)
{
    start("the Link test row: shown when we can load it (listed, or the program has it), else not");
    rooms_lobby();
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of("Link test (no players needed)") < 0, "not listed, no program: no row");
    host.missing = sd_missing;
    panel_init(&P, &host);
    panel_set_online(&P, 1, 0, "R11");
    CHECK(panel_poll(&P) == 1 && row_of("Link test (no players needed)") >= 0, "a menu that has it on its card");
    host.missing = lt_missing;
    panel_init(&P, &host);
    panel_set_online(&P, 1, 0, "R11");
    CHECK(panel_poll(&P) == 1 && row_of("Link test (no players needed)") < 0, "a menu without it");
    host.missing = 0;
}

/* rig/uxbench.py's presses on the MiSTer, replayed: it walks by counts, so a layout change shows up here first. */
static void test_uxbench_route(void)
{
    start("rig/uxbench.py: Create, down over Rooms to Players, down to Games, A, Bomberman by title order, A");
    rooms_lobby();
    fake.rooms.n = 0;
    fake_game(WH, SB_GAME_HERE | SB_GAME_PLAYABLE, "WINTER HEAT");
    fake_game(GH, SB_GAME_HERE | SB_GAME_PLAYABLE, "GUARDIAN HEROES");
    fake_game(LT, SB_GAME_HERE | SB_GAME_PLAYABLE, "LINK TEST");
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(!strcmp(at_cursor(), "Create a room"), "opens on Create: '%s'", at_cursor());
    press(PANEL_DOWN);
    CHECK(!strcmp(at_cursor(), counted("Players", 2)), "over the heading: '%s'", at_cursor());
    press(PANEL_DOWN);
    press(PANEL_A);
    CHECK(P.screen == PANEL_S_GAMES, "Games");
    for (int i = 0; i < 2; i++) press(PANEL_DOWN);      /* DIE HARD, GUARDIAN HEROES, SATURN BOMBERMAN: no LINK TEST */
    CHECK(strstr(at_cursor(), "SATURN BOMBERMAN") != 0, "on Bomberman: '%s'", at_cursor());
    fake.log[0] = '\0';
    press(PANEL_A);
    CHECK(strstr(fake.log, "do 1 0 0;do 6 0 BEA659FF;") != 0, "CREATE then GAME: %s", fake.log);

    start("rig/uxbench.py: a game disc's panel back in its room: B, right (More), up, A loads the lobby disc");
    host.back_to_lobby = host.can_rename = 1;
    panel_init(&P, &host);
    panel_set_online(&P, 1, 0, "R11");
    sbc_helper_caps |= SB_CAP_LOBBY_DISC | SB_CAP_LAUNCH;
    host_room();
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    press(PANEL_B);
    press(PANEL_RIGHT);
    CHECK(!strncmp(at_cursor(), "More", 4), "right: the last row: '%s'", at_cursor());
    press(PANEL_UP);
    CHECK(!strcmp(at_cursor(), "Load the lobby disc"), "up: '%s'", at_cursor());
    fake.pick_ret = 1;
    CHECK(panel_input(&P, PANEL_A) == PANEL_EV_LOADING && panel_loading(&P) == SB_PICK_LOBBY, "it loads");
}

static void test_delay_mode(void)
{
    start("rooms: the input delay mode: the host changes it with A, a guest sees it, an older helper shows none");
    fake_rooms_on();
    fake.st.lobby = SB_LB_IN;
    fake_peer(1, "MAC", SB_W_MENU, 0);
    fake_room(1, SB_RF_MINE | SB_RF_HOST, DH, 2, "R11", 0);
    fake_member(0, 0, SB_M_HOST, "R11");
    fake_member(1, 1, 0, "MAC");
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(P.screen == PANEL_S_ROOM, "the room is up");
    CHECK(row_of("Delay: Adaptive") < 0 && row_of("Delay: Fixed") < 0, "an older helper: no delay row");
    fake.room.dmode = SB_DM_ADAPTIVE;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    int at = row_of("Delay: Adaptive");
    CHECK(at > row_of("  Anyone in the lobby can join") && row_of("  Follows the line up and down") == at + 1,
          "under the room's privacy, with its line");
    CHECK(!shot.rows[at].grey && shot.rows[at + 1].grey, "the host's row is live, its line grey");
    fake.log[0] = '\0';
    fake.room_ret = 1;
    CHECK(choose("Delay: Adaptive") == PANEL_EV_POLL, "A on it");
    CHECK(strstr(fake.log, "do 16 1 0;") != 0, "asks for Fixed: %s", fake.log);
    fake.room.dmode = SB_DM_FIXED;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of("Delay: Fixed") == at && row_of("  Set at start; may slow down") == at + 1, "now Fixed");
    fake.log[0] = '\0';
    choose("Delay: Fixed");
    CHECK(strstr(fake.log, "do 16 2 0;") != 0, "then At breaks: %s", fake.log);
    fake.room.dmode = SB_DM_BREAKS;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    fake.log[0] = '\0';
    choose("Delay: At breaks");
    CHECK(strstr(fake.log, "do 16 0 0;") != 0, "and round to Adaptive: %s", fake.log);
    fake.room.flags = SB_RF_MINE;
    fake.room.host = 1;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    at = row_of("Delay: At breaks");
    CHECK(at >= 0 && shot.rows[at].grey && row_of("  Changes only in pauses") == at + 1, "a guest sees it, greyed");
    for (int i = 0; i < PANEL_MAX_ROWS; i++) press(PANEL_DOWN);
    for (int i = 0; i < PANEL_MAX_ROWS; i++) {
        press(PANEL_UP);
        draw();
        CHECK(shot.cursor != row_of("Delay: At breaks"), "a guest's cursor never stops on it");
    }
}

/* A disc booted for its room's start, with the Satiator menu to go back to (panel_start_only). */
static void start_only(uint8_t phase, int hosting)
{
    bm_start(phase, hosting);
    panel_start_only(&P, 1);
    CHECK(panel_poll(&P) == 1, "poll");
}

static void test_start_only(void)
{
    start("start only: a wait line while the others load; no room, no lobby, no asks");
    start_only(SB_PH_LOADING, 0);
    draw();
    CHECK(shot.n_rows == 0 && shot.cursor == -2, "no list drawn (%d rows)", shot.n_rows);
    CHECK(!strcmp(shot.text[0], "SATURN BOMBERMAN"), "title '%s'", shot.text[0]);
    CHECK(!strcmp(shot.text[1], "Waiting for PEER to load"), "line '%s'", shot.text[1]);
    CHECK(!strcmp(shot.text[2], "A+B+C+Start: leave"), "hint '%s'", shot.text[2]);
    fake_room(5, SB_RF_INVITED, DH, 12, "MAC", 1);
    CHECK(panel_poll(&P) == 1 && !panel_asking(&P), "an invite does not pop up");
    CHECK(panel_input(&P, PANEL_A) == PANEL_EV_NONE && panel_input(&P, PANEL_B) == PANEL_EV_NONE &&
          panel_input(&P, PANEL_START) == PANEL_EV_NONE, "single buttons do nothing");
    fake.room.row[2].flags = SB_M_LOADED;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    draw();
    CHECK(!strcmp(shot.text[1], "Everyone is in - starting"), "line '%s'", shot.text[1]);

    start("start only: the host cancelled: back to the menu at once, once");
    start_only(SB_PH_LOADING, 0);
    CHECK(panel_input(&P, 0) == PANEL_EV_NONE, "still loading");
    fake.room.phase = SB_PH_IDLE;
    fake.room.news_seq = 9;
    strcpy(fake.room.news, "MAC cancelled the start");
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(panel_input(&P, 0) == PANEL_EV_RETURN, "the start is over: back to the menu");
    CHECK(panel_input(&P, 0) == PANEL_EV_NONE && !P.start_only, "once; then the panel is the full one again");

    start("start only: the start timed out (no longer in the room, or a lapse): back to the menu");
    start_only(SB_PH_WAITING, 0);
    draw();
    CHECK(!strcmp(shot.text[1], "PEER did not load"), "line '%s'", shot.text[1]);
    CHECK(panel_input(&P, 0) == PANEL_EV_NONE, "waiting on the host");
    fake.room.handle = 0;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1 && panel_input(&P, 0) == PANEL_EV_RETURN, "out of the room: back");

    start("start only: the host's countdown is not the end of the start");
    start_only(SB_PH_IDLE, 1);
    CHECK(panel_input(&P, 0) == PANEL_EV_RETURN, "an idle room with no countdown is over");
    start("start only: (countdown)");
    bm_start(SB_PH_IDLE, 1);
    fake.room.flags &= (uint8_t)~SB_RF_PLAYING;
    sbc_room_secs = 3;
    panel_start_only(&P, 1);
    CHECK(panel_poll(&P) == 1 && panel_input(&P, 0) == PANEL_EV_NONE, "counting down: still waiting");

    start("start only: A+B+C+Start leaves the room for a member, cancels the start for the host");
    start_only(SB_PH_LOADING, 0);
    fake.log[0] = '\0';
    CHECK(panel_input(&P, PANEL_START | PANEL_QUIT) == PANEL_EV_RETURN, "back to the menu");
    CHECK(strstr(fake.log, "do 3 0 0;") != 0, "a member leaves: %s", fake.log);
    start("start only: (host)");
    start_only(SB_PH_LOADING, 1);
    draw();
    CHECK(!strcmp(shot.text[2], "A+B+C+Start: cancel the start"), "hint '%s'", shot.text[2]);
    fake.log[0] = '\0';
    CHECK(panel_input(&P, PANEL_QUIT) == PANEL_EV_RETURN, "back to the menu");
    CHECK(strstr(fake.log, "do 13 0 0;") != 0, "the host ends it for everyone: %s", fake.log);

    start("start only: off (a MiSTer, a disc booted alone): the room screen as before");
    bm_start(SB_PH_LOADING, 0);
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
    CHECK(row_of("Leave the room") >= 0, "the full room");
    CHECK(panel_input(&P, PANEL_QUIT) != PANEL_EV_RETURN, "A+B+C+Start is not ours to take");
}

/* ---- Aether Online Lite (#20): a game disc booted from anything but Aether shows its own game's rooms ---- */

static void lite_lobby(void)
{
    host.only_game = BM;
    fake_rooms_on();
    fake.st.lobby = SB_LB_IN;
    fake_peer(1, "MAC", SB_W_MENU, 0);
    fake_peer(2, "PEER", SB_W_MENU, 0);
    fake_game(DH, SB_GAME_HERE | SB_GAME_PLAYABLE, "DIE HARD ARCADE");
    fake_game(BM, SB_GAME_HERE | SB_GAME_PLAYABLE, "SATURN BOMBERMAN");
    sb_room_entry_t* e = fake_room(1, 0, BM, 8, "PEER", 2);
    e->idx[e->n_idx++] = 2;
    e->members = e->taken = 1;
    e = fake_room(2, 0, DH, 2, "MAC", 1);
    e->idx[e->n_idx++] = 1;
    e->members = e->taken = 1;
}

static void test_lite_lobby(void)
{
    start("lite: only this disc's game: its rooms, Create makes one for it, no game list");
    lite_lobby();
    CHECK(panel_poll(&P) == 1, "poll");
    const char* peers_room = room_row("PEER", "1/8 PUBLIC");
    const char* const want[] = {
        "In the lobby", "Create a room", counted("Rooms", 1), peers_room, "   SATURN BOMBERMAN", counted("Players", 2),
        "More: go offline",
    };
    expect_rows(want, 7);
    fake.log[0] = '\0';
    CHECK(choose("Create a room") == PANEL_EV_POLL, "create");
    CHECK(strstr(fake.log, "do 1 0 0;do 6 0 BEA659FF;") != 0, "CREATE, then GAME of this disc: %s", fake.log);
    host.only_game = 0;
}

static void test_lite_join_choice(void)
{
    start("lite: a room's join choice is Play / Watch / Cancel, as Aether's");
    lite_lobby();
    CHECK(panel_poll(&P) == 1, "poll");
    choose(room_row("PEER", "1/8 PUBLIC"));
    static const char* const j[] = { "Game: SATURN BOMBERMAN", "Seats 1/8", "In it: PEER", "Play",
                                     "  Takes an open seat - 7 free", "Watch", "  No seat: you see the game", "Cancel" };
    expect_rows(j, 8);
    CHECK(!strcmp(shot.rows[shot.cursor].text, "Play"), "the cursor starts on Play");
    fake.log[0] = '\0';
    CHECK(choose("Play") == PANEL_EV_POLL, "play");
    CHECK(!strcmp(fake.log, "do 2 1 0;"), "JOIN with a seat: %s", fake.log);
    choose(room_row("PEER", "1/8 PUBLIC"));
    fake.log[0] = '\0';
    choose("Watch");
    CHECK(!strcmp(fake.log, "do 2 1 1;"), "JOIN to watch: %s", fake.log);
    choose(room_row("PEER", "1/8 PUBLIC"));
    choose("Cancel");
    CHECK(P.screen == PANEL_S_LOBBY, "Cancel: back to the rooms");
    fake.rooms.room[0].taken = 8;                 /* full: Play waits for the next game */
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    choose(room_row("PEER", "8/8 PUBLIC"));
    CHECK(row_of("  Waits in line for next game") == 4, "full: the wait line");
    fake.log[0] = '\0';
    choose("Play");
    CHECK(!strcmp(fake.log, "do 2 1 0;do 17 0 0;"), "JOIN, then the wait line: %s", fake.log);
    fake.rooms.room[0].taken = 1;
    fake.rooms.room[0].flags = SB_RF_PLAYING;     /* a game is on: watch it, then play */
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    choose(room_row("PEER", "1/8 PUBLIC"));
    CHECK(row_of("  Game on: watch, then play") == 4, "playing: the wait line");
    fake.log[0] = '\0';
    choose("Play");
    CHECK(!strcmp(fake.log, "do 2 1 0;do 17 0 0;"), "JOIN, then the wait line: %s", fake.log);
    host.only_game = 0;
}

/* A Lite room as Aether's: MAC hosts in P1, we sit in P2 (or host), PEER is ready in P3; 12 seats, two in two columns. */
static void lite_room_of_three(int hosting)
{
    bm_start(SB_PH_IDLE, hosting);
    host.only_game = BM;
    fake.room.flags &= (uint8_t)~SB_RF_PLAYING;
    for (int i = 0; i < 3; i++) fake.room.row[i].flags &= (uint8_t)~(SB_M_LOADED | SB_M_LOADING);
    fake.room.n_ready = 3;
    fake.room.row[2].ready = 1;
    fake.room.dmode = SB_DM_ADAPTIVE;
    fake.st.want = 0;
    CHECK(panel_poll(&P) == 1, "poll");
    in_room_at_boot();
}

static const char* at(void) { draw(); return shot.cursor >= 0 ? shot.rows[shot.cursor].text : "(none)"; }
static int lite_go(unsigned b, const char* want)
{
    press(b);
    CHECK(!strcmp(at(), want), "after %x: on '%s', not '%s'", b, at(), want);
    return !strcmp(at(), want);
}

static void test_lite_room(void)
{
    start("lite: the room is Aether's places: the seats, the waiting area's button, the line and watchers");
    lite_room_of_three(0);
    static const char* const want[] = { "", "P1  MAC", "P2  R11", "P3  PEER", "P4  Open", "P5  Open", "P6  Open",
                                        "P7  Open", "P8  Open", "P9  Open", "P10 Open", "P11 Open", "P12 Open", "Watch" };
    expect_rows(want, 14);
    CHECK(!strcmp(at(), "P1  MAC"), "the cursor starts on P1: '%s'", at());
    CHECK(row_of("Game: SATURN BOMBERMAN") < 0 && row_of("Ready") < 0, "no game row, no Ready row: the game is fixed");

    start("lite: the d-pad walks Aether's seat grid, then the waiting area's button and the places");
    lite_room_of_three(0);
    lite_go(PANEL_RIGHT, "P2  R11");
    lite_go(PANEL_DOWN, "P4  Open");
    lite_go(PANEL_LEFT, "P3  PEER");
    lite_go(PANEL_UP, "P1  MAC");
    lite_go(PANEL_UP, "P1  MAC");                  /* a guest has no settings above the seats */
    for (int i = 0; i < 6; i++) press(PANEL_DOWN);
    CHECK(!strcmp(at(), "Watch"), "below the last row of seats: the button ('%s')", at());
    lite_go(PANEL_LEFT, "P12 Open");
    lite_go(PANEL_RIGHT, "Watch");

    start("lite: A on a place does its one thing at once; Y is Ready");
    lite_room_of_three(0);
    fake.log[0] = '\0';
    press(PANEL_Y);
    CHECK(!strcmp(fake.log, "do 19 0 0;"), "READY: %s", fake.log);
    fake.room.row[1].ready = 1;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    fake.log[0] = '\0';
    press(PANEL_Y);
    CHECK(!strcmp(fake.log, "do 20 0 0;"), "UNREADY: %s", fake.log);
    fake.room.n_ready = 0;                        /* a helper without Ready: Y does nothing */
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    fake.log[0] = '\0';
    press(PANEL_Y);
    CHECK(!fake.log[0], "no Ready: %s", fake.log);
    lite_go(PANEL_RIGHT, "P2  R11");
    fake.log[0] = '\0';
    CHECK(panel_input(&P, PANEL_A) == PANEL_EV_POLL && !strcmp(fake.log, "do 8 255 0;"), "our seat: Watch: %s", fake.log);
    CHECK(!P.ldl, "no popup for one thing");
    lite_go(PANEL_DOWN, "P4  Open");
    fake.log[0] = '\0';
    CHECK(panel_input(&P, PANEL_A) == PANEL_EV_POLL && !strcmp(fake.log, "do 8 3 0;"), "an open seat: take it: %s", fake.log);
    lite_go(PANEL_LEFT, "P3  PEER");
    press(PANEL_A);
    CHECK(P.screen == PANEL_S_PLAYER && P.peer == 2, "another player: their card (screen %d)", P.screen);

    start("lite: watching, the button joins the wait line and leaves it, and the cursor stays on it");
    lite_room_of_three(0);
    fake.room.row[1].seat = SB_SEAT_NONE;
    fake.room.my_seat = SB_SEAT_NONE;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of("Join the wait line") >= 0 && row_of("R11") >= 0, "the button and us watching");
    for (int i = 0; i < 6; i++) press(PANEL_DOWN);
    CHECK(!strcmp(at(), "Join the wait line"), "on the button ('%s')", at());
    fake.log[0] = '\0';
    press(PANEL_A);
    CHECK(!strcmp(fake.log, "do 17 0 0;") && !strcmp(at(), "Join the wait line"), "WAIT: %s", fake.log);
    fake.room.row[1].line = 1;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(!strcmp(at(), "Leave the wait line") && row_of("1   R11") >= 0, "in the line: '%s'", at());
    fake.log[0] = '\0';
    press(PANEL_A);
    CHECK(!strcmp(fake.log, "do 18 0 0;"), "UNWAIT: %s", fake.log);
    lite_go(PANEL_DOWN, "1   R11");
    fake.log[0] = '\0';
    press(PANEL_A);
    CHECK(!strcmp(fake.log, "do 18 0 0;"), "A on us in the line: Watch instead: %s", fake.log);

    start("lite: B asks Leave / Stay, Stay first");
    lite_room_of_three(0);
    press(PANEL_B);
    CHECK(P.ldl == PANEL_LDL_LEAVE && P.ldl_sel == 1, "the dialog, on Stay");
    fake.log[0] = '\0';
    press(PANEL_A);
    CHECK(!P.ldl && !fake.log[0] && P.screen == PANEL_S_ROOM, "Stay: %s", fake.log);
    press(PANEL_B);
    press(PANEL_LEFT);
    CHECK(panel_input(&P, PANEL_A) == PANEL_EV_POLL && strstr(fake.log, "do 3 0 0;") && P.screen == PANEL_S_LOBBY,
          "Leave: %s", fake.log);

    start("lite: the start, the countdown and a game on say so on the news line");
    lite_room_of_three(0);
    sbc_room_secs = 4;
    CHECK(panel_poll(&P) == 1, "poll");
    press(PANEL_B);
    CHECK(P.ldl == PANEL_LDL_LEAVE, "the countdown: a guest's B asks to leave");
    fake.room.phase = SB_PH_LOADING;
    fake.room.row[0].flags |= SB_M_LOADING;
    sbc_room_secs = 45;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    draw();
    CHECK(!strcmp(shot.rows[0].text, "Waiting for 1 to load"), "'%s'", shot.rows[0].text);
    fake.room.phase = SB_PH_PLAYING;
    fake.room.flags |= SB_RF_PLAYING;
    fake.room.row[1].seat = SB_SEAT_NONE;
    fake.room.row[0].flags &= (uint8_t)~SB_M_LOADING;
    fake_rooms_changed();
    CHECK(panel_poll(&P) == 1, "poll");
    draw();
    CHECK(!strcmp(shot.rows[0].text, "A game is on: you watch, then p"), "'%s' (a row's 31)", shot.rows[0].text);
    host.only_game = 0;
}

static void test_lite_host(void)
{
    start("lite: the host's settings sit above the seats and change with A");
    lite_room_of_three(1);
    CHECK(row_of("ROOM Public") >= 0 && row_of("DELAY Adaptive") >= 0, "the settings rows");
    CHECK(row_of("Game: SATURN BOMBERMAN") < 0, "no game row: the game is this disc's");
    lite_go(PANEL_UP, "DELAY Adaptive");
    lite_go(PANEL_UP, "ROOM Public");
    fake.log[0] = '\0';
    press(PANEL_A);
    CHECK(!strcmp(fake.log, "do 7 1 0;"), "PRIVATE: %s", fake.log);
    lite_go(PANEL_DOWN, "DELAY Adaptive");
    fake.log[0] = '\0';
    press(PANEL_A);
    CHECK(!strcmp(fake.log, "do 16 1 0;"), "DELAY: %s", fake.log);
    lite_go(PANEL_DOWN, "P1  R11");

    start("lite: A on another player opens the host's popup: move, watch, remove, card");
    lite_room_of_three(1);
    lite_go(PANEL_RIGHT, "P2  MAC");
    CHECK(panel_input(&P, PANEL_A) == PANEL_EV_NONE && P.ldl == PANEL_LDL_ACTS && P.n_lact == 4, "the popup (%d)", P.n_lact);
    press(PANEL_B);
    CHECK(!P.ldl, "B closes it");
    press(PANEL_A);
    press(PANEL_DOWN);
    fake.log[0] = '\0';
    press(PANEL_A);
    CHECK(!strcmp(fake.log, "do 8 255 1;"), "Move to watching: %s", fake.log);
    press(PANEL_A);
    press(PANEL_UP);
    press(PANEL_UP);
    fake.log[0] = '\0';
    press(PANEL_A);
    CHECK(!strcmp(fake.log, "do 14 1 0;"), "Remove from room: %s", fake.log);
    press(PANEL_A);
    press(PANEL_A);                               /* Move to a seat: the next A on an open seat */
    draw();
    CHECK(P.lmove == 2 && !strcmp(shot.rows[0].text, "Pick a seat for MAC"), "picking: '%s'", shot.rows[0].text);
    lite_go(PANEL_DOWN, "P4  Open");
    fake.log[0] = '\0';
    press(PANEL_A);
    CHECK(!strcmp(fake.log, "do 8 3 1;") && !P.lmove, "MAC to P4: %s", fake.log);

    start("lite: the host's Start, X and the countdown's B");
    lite_room_of_three(1);
    fake.log[0] = '\0';
    press(PANEL_START);
    CHECK(!strcmp(fake.log, "do 11 0 0;"), "START: %s", fake.log);
    sbc_room_secs = 3;
    CHECK(panel_poll(&P) == 1, "poll");
    fake.log[0] = '\0';
    press(PANEL_A);
    press(PANEL_B);
    CHECK(!strcmp(fake.log, "do 12 3 0;"), "the countdown: only B, it cancels: %s", fake.log);
    sbc_room_secs = 0xFF;
    CHECK(panel_poll(&P) == 1, "poll");
    press(PANEL_X);
    CHECK(P.screen == PANEL_S_INVITE, "X: invite (screen %d)", P.screen);
    host.only_game = 0;
}

static void test_lite_no_menu_row(void)
{
    start("lite: no menu to go back to, online or not (the Beetle rig showed it on a Lite boot)");
    host.exit_row = "Back to the Satiator menu";
    lite_lobby();
    CHECK(panel_poll(&P) == 1, "poll");
    CHECK(row_of("Back to the Satiator menu") < 0, "online: no menu row");
    panel_set_online(&P, 0, "No helper answered", "R11");
    CHECK(row_of("Call the helper again") >= 0 && row_of("Back to the Satiator menu") < 0, "offline: no menu row");
    host.only_game = 0;
    panel_set_online(&P, 1, 0, "R11");
    CHECK(panel_poll(&P) == 1 && row_of("Back to the Satiator menu") >= 0, "a disc booted from a menu keeps the row");
}

int main(void)
{
    test_lobby_rows();
    test_returning_row();
    test_pages();
    test_partner_games();
    test_ask_prompt();
    test_player_screen();
    test_picks();
    test_menu_host();
    test_partner_pick_loads();
    test_offline();
    test_offline_calls();
    test_scroll();
    test_cursor_skips_headings();
    test_solo_pick_opens_a_room();
    test_game_disc_host();
    test_rooms_lobby_and_join();
    test_rooms_host();
    test_room_invite_prompt();
    test_room_start_feedback();
    test_room_start_countdown();
    test_room_start_without_them();
    test_seats_past_the_game_sit_out();
    test_owners_are_offered_the_seats();
    test_self_into_a_seat_that_sits_out();
    test_the_cursor_keeps_its_row();
    test_room_invite_from_the_player();
    test_news();
    test_playing_without_us();
    test_reset_hints();
    test_status_stays_in_view();
    test_leave_and_name();
    test_round4_cursors_and_words();
    test_round5_cursors_and_rows();
    test_round6();
    test_rooms_first();
    test_rooms_first_room_and_games();
    test_uxbench_route();
    test_link_test_row();
    test_rooms_first_partner();
    test_delay_mode();
    test_start_only();
    test_lite_lobby();
    test_lite_join_choice();
    test_lite_room();
    test_lite_host();
    test_lite_no_menu_row();
    printf("%d checks, %d failed\n", checks, fails);
    return fails != 0;
}
