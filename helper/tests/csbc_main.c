/* Host driver for sbc.c, used by test_lobby.py against a real Helper. Usage: csbc IN_FD OUT_FD
 * (the UART). One command per stdin line, one result line on stdout:
 *   hello CAPS TRIES GAME TITLE | hello_sb GAME TITLE  -> "ok NAME CAPS" or "fail ERR"
 *   hello_disc CAPS TRIES GAME FILES WHOLE TITLE      -> the same, with the two disc ids after the title
 *   discid HEX                                         -> sbc_disc_id of those bytes, %08X
 *   poll | poll_sb                     -> "1 FLAGS N", "2 GAME MASTER SEED SEED2", "3 GAME WHY TITLE|PARTNER", "0 ERR"
 *   pick GAME                                          -> R
 *   mygames GEN [ID=TITLE ...] (titles use _ for space) -> 1 or 0
 *   loading GAME FAILED                                -> 1 or 0
 *   gens  -> "ROOMS_GEN ROOM_GEN" (of the last poll) | do OP A B -> R
 *   rooms -> "N|handle flags game seats taken members host idx,idx name|..." or "fail ERR"
 *   room  -> "handle flags game seats my_seat host note N|idx seat flags req name|..." or "fail ERR"
 *   wait Y -> R (ROOM_DO 17 / 18) | line -> "N|name:place|..." (each row's place in the wait line, 0: none)
 *   pings -> "N|name:ms|..." (the last poll's peers, 65535: unknown) | rping -> the same for our room's rows
 *   ready -> "N_READY|name:ready|..." (the rows the ROOM tail gave a Ready bit, then each row's)
 *   step Y -> sets sbc_step (one try a call)
 *   pollall -> every page as the panel reads them: "1 POLLS N" or "0 ERR" | rows -> "N|idx:name:where|..."
 *   rgen -> "ROSTER_GEN PASS_GEN" | bytes -> "TX RX" on the UART since the last bytes | forget -> a zeroed state
 *   rpad -> "FRAME HELD" (the remote pad now) | rpad_at FRAME -> HELD | padin HEX -> sbc_pad_in(bytes), then HELD */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/select.h>
#include <unistd.h>

#include <saturn_io/net.h>

#include "nlc.h"
#include "sbc.h"

uint32_t g_frames, g_fps = 60;
static int in_fd, out_fd;
static unsigned long tx_bytes, rx_bytes;

void tick_quiet(void) { g_frames++; }
bool before(uint32_t deadline) { return (int32_t)(g_frames - deadline) < 0; }
void nlc_drain(void) {}
int saturn_io_modem_dcd(void) { return 1; }

int saturn_io_read_raw(uint8_t* buf, int max)
{
    fd_set r;
    struct timeval tv = { 0, 3000 };
    FD_ZERO(&r);
    FD_SET(in_fd, &r);
    if (select(in_fd + 1, &r, 0, 0, &tv) <= 0) return 0;
    int n = (int)read(in_fd, buf, (size_t)max);
    if (n > 0) rx_bytes += (unsigned long)n;
    return n > 0 ? n : 0;
}

int saturn_io_write_raw(const uint8_t* buf, int len)
{
    tx_bytes += (unsigned long)len;
    return (int)write(out_fd, buf, (size_t)len);
}

static sb_state_t st;               /* the last poll's (pings reads it) */
static int n_games;
static uint32_t ids[64];
static char titles[64][32];

static const char* game_at(int i, uint32_t* id)
{
    *id = ids[i];
    return titles[i];
}

static void unscore(char* s)
{
    for (; *s; s++) if (*s == '_') *s = ' ';
}

int main(int argc, char** argv)
{
    char line[1024], cmd[32], name[13], title[64];
    if (argc != 3) return 2;
    in_fd = atoi(argv[1]);
    out_fd = atoi(argv[2]);
    setvbuf(stdout, 0, _IOLBF, 0);
    while (fgets(line, sizeof(line), stdin)) {
        unsigned long a = 0, b = 0, c = 0;
        int at = 0;
        if (sscanf(line, "%31s %n", cmd, &at) != 1) continue;
        char* rest = line + at;
        rest[strcspn(rest, "\n")] = '\0';
        if (strcmp(cmd, "hello") == 0 || strcmp(cmd, "hello_sb") == 0) {
            bool ok;
            title[0] = '\0';
            if (cmd[5]) {
                sscanf(rest, "%lx %63[^\n]", &c, title);
                ok = sbc_hello((uint32_t)c, title, name);
            } else {
                sscanf(rest, "%lx %lu %lx %63[^\n]", &a, &b, &c, title);
                ok = sbc_hello_as((uint32_t)a, (int)b, (uint32_t)c, title, name);
            }
            if (ok) printf("ok %s %08X\n", name[0] ? name : "-", (unsigned)sbc_helper_caps);
            else printf("fail %d\n", sbc_error);
        } else if (strcmp(cmd, "hello_disc") == 0) {
            unsigned long d0 = 0, d1 = 0;
            uint32_t disc[2];
            title[0] = '\0';
            sscanf(rest, "%lx %lu %lx %lx %lx %63[^\n]", &a, &b, &c, &d0, &d1, title);
            disc[0] = (uint32_t)d0;
            disc[1] = (uint32_t)d1;
            if (sbc_hello_disc((uint32_t)a, (int)b, (uint32_t)c, title, disc, name))
                printf("ok %s %08X\n", name[0] ? name : "-", (unsigned)sbc_helper_caps);
            else
                printf("fail %d\n", sbc_error);
        } else if (strcmp(cmd, "discid") == 0) {
            static uint8_t buf[512];
            uint32_t n = 0;
            unsigned int v;
            while (n < sizeof(buf) && sscanf(rest + 2 * n, "%2x", &v) == 1) buf[n++] = (uint8_t)v;
            printf("%08X\n", (unsigned)sbc_disc_id(buf, n));
        } else if (strcmp(cmd, "poll") == 0 || strcmp(cmd, "poll_sb") == 0) {
            sb_start_t start;
            sb_load_t load;
            uint8_t next;
            int r = cmd[4] ? sbc_poll(&st, &start, 0, false, &next)
                           : sbc_poll_menu(&st, &start, &load, 0, false, &next);
            if (r == 1) printf("1 %d %d\n", st.flags, st.n);
            else if (r == 2) printf("2 %08X %d %08X %08X\n", (unsigned)start.game, start.master, (unsigned)start.seed,
                                    (unsigned)start.seed2);
            else if (r == 3) printf("3 %08X %d %s|%s\n", (unsigned)load.game, load.why, load.title, load.partner);
            else printf("0 %d\n", sbc_error);
        } else if (strcmp(cmd, "pollall") == 0) {
            sb_start_t start;
            sb_load_t load;
            uint8_t page = 0, next = 0;
            int r, polls = 0;
            do {
                r = sbc_poll_menu(&st, &start, &load, page, false, &next);
                polls++;
                if (r != 1) break;
                page = next;
            } while (page && polls < SB_MAX_PEERS);
            if (r == 1) printf("1 %d %d\n", polls, st.n);
            else printf("0 %d\n", sbc_error);
        } else if (strcmp(cmd, "rows") == 0) {
            printf("%d", st.n);
            for (int i = 0; i < st.n && i < SB_MAX_PEERS; i++)
                printf("|%d:%s:%d", st.peer[i].idx, st.peer[i].name, st.peer[i].where);
            printf("\n");
        } else if (strcmp(cmd, "rgen") == 0) {
            printf("%d %d\n", st.roster_gen, st.pass_gen);
        } else if (strcmp(cmd, "bytes") == 0) {
            printf("%lu %lu\n", tx_bytes, rx_bytes);
            tx_bytes = rx_bytes = 0;
        } else if (strcmp(cmd, "forget") == 0) {
            memset(&st, 0, sizeof st);
            printf("ok\n");
        } else if (strcmp(cmd, "pick") == 0) {
            sscanf(rest, "%lx", &a);
            printf("%d\n", sbc_pick((uint32_t)a));
        } else if (strcmp(cmd, "mygames") == 0) {
            char* tok = strtok(rest, " ");
            a = tok ? strtoul(tok, 0, 0) : 0;
            n_games = 0;
            while ((tok = strtok(0, " ")) && n_games < 64) {
                char* eq = strchr(tok, '=');
                if (!eq) continue;
                ids[n_games] = (uint32_t)strtoul(tok, 0, 16);
                snprintf(titles[n_games], sizeof(titles[0]), "%s", eq + 1);
                unscore(titles[n_games++]);
            }
            printf("%d\n", sbc_my_games((uint8_t)a, n_games, game_at));
        } else if (strcmp(cmd, "loading") == 0) {
            sscanf(rest, "%lx %lu", &a, &b);
            printf("%d\n", sbc_loading((uint32_t)a, b != 0));
        } else if (strcmp(cmd, "gens") == 0) {
            printf("%d %d\n", sbc_rooms_gen, sbc_room_gen);
        } else if (strcmp(cmd, "start") == 0) {
            static sb_room_t r;
            if (!sbc_room(&r)) { printf("fail %d\n", sbc_error); continue; }
            printf("%d %d %d %d %s\n", r.phase, r.used, sbc_room_secs, r.news_seq, r.news);
        } else if (strcmp(cmd, "tail") == 0) {
            static sb_room_t r;
            if (!sbc_room(&r)) { printf("fail %d\n", sbc_error); continue; }
            printf("%d\n", r.next);
        } else if (strcmp(cmd, "dmode") == 0) {
            static sb_room_t r;
            if (!sbc_room(&r)) { printf("fail %d\n", sbc_error); continue; }
            printf("%d\n", r.dmode);
        } else if (strcmp(cmd, "do") == 0) {
            sscanf(rest, "%lu %lu %lx", &a, &b, &c);
            printf("%d\n", sbc_room_do((uint8_t)a, (uint8_t)b, (uint32_t)c));
        } else if (strcmp(cmd, "step") == 0) {
            sscanf(rest, "%lu", &a);
            sbc_step = a != 0;
            printf("%d\n", sbc_step);
        } else if (strcmp(cmd, "rpad") == 0) {
            printf("%u %x\n", (unsigned)g_frames, sbc_remote_pad(g_frames));
        } else if (strcmp(cmd, "rpad_at") == 0) {
            sscanf(rest, "%lu", &a);
            printf("%x\n", sbc_remote_pad((uint32_t)a));
        } else if (strcmp(cmd, "padin") == 0) {
            uint8_t b[16];
            int n = 0;
            unsigned v;
            while (n < 16 && sscanf(rest + 2 * n, "%2x", &v) == 1) b[n++] = (uint8_t)v;
            sbc_pad_in(b, n);
            printf("%x\n", sbc_remote_pad(g_frames));
        } else if (strcmp(cmd, "wait") == 0) {
            sscanf(rest, "%lu", &a);
            printf("%d\n", sbc_room_wait(a != 0));
        } else if (strcmp(cmd, "pings") == 0) {
            printf("%d", st.n);
            for (int i = 0; i < st.n; i++) printf("|%s:%u", st.peer[i].name, (unsigned)st.peer[i].ping);
            printf("\n");
        } else if (strcmp(cmd, "rping") == 0) {
            static sb_room_t r;
            if (!sbc_room(&r)) { printf("fail %d\n", sbc_error); continue; }
            printf("%d", r.n);
            for (int i = 0; i < r.n; i++) printf("|%s:%u", r.row[i].name, (unsigned)r.row[i].ping);
            printf("\n");
        } else if (strcmp(cmd, "ready") == 0) {
            static sb_room_t r;
            if (!sbc_room(&r)) { printf("fail %d\n", sbc_error); continue; }
            printf("%d", r.n_ready);
            for (int i = 0; i < r.n; i++) printf("|%s:%d", r.row[i].name, r.row[i].ready);
            printf("\n");
        } else if (strcmp(cmd, "line") == 0) {
            static sb_room_t r;
            if (!sbc_room(&r)) { printf("fail %d\n", sbc_error); continue; }
            printf("%d", r.n);
            for (int i = 0; i < r.n; i++) printf("|%s:%d", r.row[i].name, r.row[i].line);
            printf("\n");
        } else if (strcmp(cmd, "rooms") == 0) {
            static sb_rooms_t rs;
            if (!sbc_rooms(&rs)) { printf("fail %d\n", sbc_error); continue; }
            printf("%d", rs.n);
            for (int i = 0; i < rs.n; i++) {
                const sb_room_entry_t* e = &rs.room[i];
                printf("|%d %d %08X %d %d %d %d ", e->handle, e->flags, (unsigned)e->game, e->seats, e->taken,
                       e->members, e->host);
                for (int k = 0; k < e->n_idx; k++) printf("%s%d", k ? "," : "", e->idx[k]);
                printf(" %s", e->host_name);
            }
            printf("\n");
        } else if (strcmp(cmd, "room") == 0) {
            static sb_room_t r;
            if (!sbc_room(&r)) { printf("fail %d\n", sbc_error); continue; }
            printf("%d %d %08X %d %d %d %d %d", r.handle, r.flags, (unsigned)r.game, r.seats, r.my_seat, r.host, r.note,
                   r.n);
            for (int i = 0; i < r.n; i++)
                printf("|%d %d %d %d %s", r.row[i].idx, r.row[i].seat, r.row[i].flags, r.row[i].req, r.row[i].name);
            printf("\n");
        } else {
            printf("? %s\n", cmd);
        }
    }
    return 0;
}
