/* g5_logic.h on the host for test_g5.py: one command a line on stdin, one answer line each. sim* run two consoles
 * against a model of the helper's relay (bundle f: the pads of frame f - delay, one repeat, one equal frame dropped). */
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include "g5_logic.h"

static struct g5_hello H;
static struct g5_cfg C;
static struct g5_edges E;

static unsigned hexbyte(const char *p)
{
    unsigned v;
    sscanf(p, "%2x", &v);
    return v;
}

/* ---- the relay model ---- */
#define SIM_RUNS 600
static g5_u32 pads[G5_NP][SIM_RUNS];
static int pmap[SIM_RUNS];

/* Pad frame for each bundle: f - d, +1 delay from `rep` on (that bundle repeats the one before), -1 from the first
 * frame >= `drop` whose pad frame equals the one before it (a dropped frame loses nothing). Computed lazily: a drop
 * decision needs the pads up to that frame, which exist by the time bundle f is built. */
static int sim_frame(int f, int d, int rep, int drop, int *dropped)
{
    int p = f - d - (rep >= 0 && f >= rep) + *dropped;

    if (drop >= 0 && !*dropped && f >= drop && p + 1 <= f && p >= 1 && p + 1 < SIM_RUNS &&
        pads[0][p + 1] == pads[0][p] && pads[1][p + 1] == pads[1][p]) {
        *dropped = 1;
        p++;
    }
    return p;
}

static void sim_row(int f, int d, int rep, int drop, int *dropped, g5_u32 *row)
{
    int p = sim_frame(f, d, rep, drop, dropped), i;

    pmap[f] = p;
    for (i = 0; i < G5_NP; i++)
        row[i] = p >= 0 ? pads[i][p] : 0;
}

/* Two consoles discover their seats. Console i's k-th nonce draw uses entropy e[i] * (k + 1) + k; `collide` forces
 * round 0's nonces equal. Prints: seat0 seat1 decided-run0 decided-run1 round0 round1, or "fail ..." */
static void sim_hello(int d, unsigned e0, unsigned e1, int rep, int drop, int collide)
{
    struct g5_hello h[G5_NP];
    unsigned e[G5_NP] = {e0, e1}, draws[G5_NP] = {0, 0};
    int done[G5_NP] = {-1, -1}, dropped = 0, f, i;
    g5_u32 row[G5_NP];

    memset(h, 0, sizeof h);
    memset(pads, 0, sizeof pads);
    for (i = 0; i < G5_NP; i++)
        h[i].nonce[0] = collide ? 0x1234 : g5_nonce(0, e[i] * (draws[i]++ + 1) + 0);
    for (f = 0; f < SIM_RUNS; f++) {
        for (i = 0; i < G5_NP; i++)
            pads[i][f] = done[i] >= 0 ? g5_menu_word(0xFFFF, 0, 0) :
                         g5_hello_word(h[i].round, h[i].nonce[h[i].round % G5_ROUNDS]);
        sim_row(f, d, rep, drop, &dropped, row);
        for (i = 0; i < G5_NP; i++) {
            g5_u32 r;
            if (done[i] >= 0)
                continue;
            r = g5_hello_row(&h[i], row);
            if (r == G5_HELLO_REROLL) {
                if (h[i].round >= G5_ROUNDS) {
                    printf("fail rounds %u at %d\n", h[i].round, f);
                    return;
                }
                h[i].nonce[h[i].round % G5_ROUNDS] = g5_nonce(h[i].nonce[(h[i].round - 1) % G5_ROUNDS],
                                                               e[i] * (draws[i] + 1) + draws[i]);
                draws[i]++;
            } else if (r == G5_HELLO_SEAT) {
                done[i] = f;
            } else if (r == G5_HELLO_LOST) {
                printf("fail lost %d at %d\n", i, f);
                return;
            }
        }
        if (done[0] >= 0 && done[1] >= 0)
            break;
    }
    if (done[0] < 0 || done[1] < 0) {
        printf("fail undecided\n");
        return;
    }
    printf("%u %u %d %d %u %u\n", h[0].seat, h[1].seat, done[0], done[1], h[0].round, h[1].round);
}

/* Two consoles in seats 0 and 1 stream `streams` config exchanges back to back after `lead` menu runs (each console's
 * bytes: 16 * stream + 3 * seat + k). Prints, per stream: the run each console finished, and whether each got the
 * other's bytes exactly. */
static void sim_cfg(int d, int rep, int drop, int streams, int lead)
{
    struct g5_cfg c[G5_NP];
    int f = 0, i, k, n, dropped = 0;
    g5_u32 row[G5_NP];

    memset(c, 0, sizeof c);
    memset(pads, 0, sizeof pads);
    for (; f < lead; f++) {
        for (i = 0; i < G5_NP; i++)
            pads[i][f] = g5_menu_word(0xFFFF, 0, 0);
        sim_row(f, d, rep, drop, &dropped, row);
    }
    for (n = 0; n < streams; n++) {
        int end[G5_NP] = {-1, -1};
        for (i = 0; i < G5_NP; i++) {
            g5_u8 mine[32];
            for (k = 0; k < 32; k++)
                mine[k] = (g5_u8)(17 * n + 3 * i + 5 * k);
            g5_cfg_start(&c[i], mine);
        }
        for (; f < SIM_RUNS && (end[0] < 0 || end[1] < 0); f++) {
            for (i = 0; i < G5_NP; i++)
                pads[i][f] = end[i] >= 0 ? g5_menu_word(0xFFFF, 0, 0) : g5_cfg_up(&c[i]);
            sim_row(f, d, rep, drop, &dropped, row);
            for (i = 0; i < G5_NP; i++)
                if (end[i] < 0 && g5_cfg_row(&c[i], row, (g5_u32)i))
                    end[i] = f;
        }
        for (i = 0; i < G5_NP; i++) {
            int ok = 1;
            for (k = 0; k < 32; k++)
                ok &= g5_cfg_peer_byte(&c[i], (g5_u32)k) == (g5_u8)(17 * n + 3 * (1 - i) + 5 * k);
            printf("%s%d %d", i ? " " : "", end[i], ok);
        }
        printf(n + 1 < streams ? " | " : "\n");
    }
}

/* Every word the hook can send, over each encoder's whole input domain (and pad 0, its old-run STALLs), one character
 * each: '-' never sent, '1' sent exactly when the player holds A+B+C+Start, '0' sent only otherwise, 'X' both. */
static char word_map[0x10000];

static void mark(g5_u32 w, int leave)
{
    char c = leave ? '1' : '0';

    w &= 0xFFFFu;
    word_map[w] = word_map[w] == '-' || word_map[w] == c ? c : 'X';
}

static void words(void)
{
    g5_u32 v, r, q;

    memset(word_map, '-', sizeof word_map);
    mark(0, 0);
    for (v = 0; v < 0x10000u; v++)
        for (q = 0; q < 2; q++) {
            mark(g5_battle_word((g5_u16)v, q), q || (v & G5_QUIT) == G5_QUIT);        /* v: the game's held word */
            for (r = 0; r < 2; r++)
                mark(g5_menu_word((g5_u16)v, r, q), q || !(v & G5_QUIT));             /* v: the raw pad */
        }
    for (r = 0; r < 4; r++)
        for (v = 0; v < 0x800u; v++)
            mark(g5_hello_word(r, v), 0);
    for (r = 0; r < 4; r++)
        for (v = 0; v < 64u * 16u; v++)
            mark(g5_cfg_word(r, v >> 4, v & 15u), 0);
    fwrite(word_map, 1, sizeof word_map, stdout);
    putchar('\n');
}

int main(void)
{
    char line[4096], cmd[32];
    unsigned a[8];
    unsigned i;

    while (fgets(line, sizeof line, stdin)) {
        if (sscanf(line, "%31s", cmd) != 1)
            continue;
        if (!strcmp(cmd, "seats")) {
            sscanf(line, "%*s %x", &a[0]);
            printf("%u\n", g5_seats(a[0]));
        } else if (!strcmp(cmd, "kind")) {
            sscanf(line, "%*s %x", &a[0]);
            printf("%u\n", g5_kind(a[0]));
        } else if (!strcmp(cmd, "bword")) {
            a[1] = 0;
            sscanf(line, "%*s %x %u", &a[0], &a[1]);
            printf("%04x\n", g5_battle_word((g5_u16)a[0], a[1]));
        } else if (!strcmp(cmd, "bslot")) {
            g5_u16 h, p;
            sscanf(line, "%*s %u %x", &a[0], &a[1]);
            g5_battle_slot(&E, a[0], a[1], &h, &p);
            printf("%04x %04x\n", h, p);
        } else if (!strcmp(cmd, "mword")) {
            a[2] = 0;
            sscanf(line, "%*s %x %u %u", &a[0], &a[1], &a[2]);
            printf("%04x\n", g5_menu_word((g5_u16)a[0], a[1], a[2]));
        } else if (!strcmp(cmd, "mslot")) {
            g5_u16 w0, w1;
            g5_u32 r;
            sscanf(line, "%*s %u %x", &a[0], &a[1]);
            g5_menu_slot(&E, a[0], a[1], &w0, &w1, &r);
            printf("%04x %04x %u\n", w0, w1, r);
        } else if (!strcmp(cmd, "hash")) {
            sscanf(line, "%*s %x", &a[0]);
            printf("%u\n", g5_hash6(a[0]));
        } else if (!strcmp(cmd, "nonce")) {
            sscanf(line, "%*s %x %x", &a[0], &a[1]);
            printf("%04x\n", g5_nonce(a[0], a[1]));
        } else if (!strcmp(cmd, "hword")) {
            sscanf(line, "%*s %u %x", &a[0], &a[1]);
            printf("%04x\n", g5_hello_word(a[0], a[1]));
        } else if (!strcmp(cmd, "ereset")) {
            memset(&E, 0, sizeof E);
            puts("ok");
        } else if (!strcmp(cmd, "hreset")) {
            memset(&H, 0, sizeof H);
            puts("ok");
        } else if (!strcmp(cmd, "hset")) {
            sscanf(line, "%*s %u %x", &a[0], &a[1]);
            H.nonce[a[0] % G5_ROUNDS] = (g5_u16)a[1];
            puts("ok");
        } else if (!strcmp(cmd, "hrow")) {
            g5_u32 row[G5_NP], r;
            sscanf(line, "%*s %x %x", &a[0], &a[1]);
            row[0] = a[0];
            row[1] = a[1];
            r = g5_hello_row(&H, row);
            printf("%u %u %u\n", r, H.round, H.seat);
        } else if (!strcmp(cmd, "cstart")) {
            g5_u8 mine[32];
            const char *p = strchr(line, ' ') + 1;
            for (i = 0; i < 32; i++)
                mine[i] = (g5_u8)hexbyte(p + 2 * i);
            g5_cfg_start(&C, mine);
            printf("%u\n", C.gen);
        } else if (!strcmp(cmd, "cup")) {
            printf("%04x\n", g5_cfg_up(&C));
        } else if (!strcmp(cmd, "crow")) {
            g5_u32 row[G5_NP], r;
            sscanf(line, "%*s %x %x %u", &a[0], &a[1], &a[2]);
            row[0] = a[0];
            row[1] = a[1];
            r = g5_cfg_row(&C, row, a[2]);
            printf("%u %u\n", r, C.left);
        } else if (!strcmp(cmd, "cpeer")) {
            for (i = 0; i < 32; i++)
                printf("%02x", g5_cfg_peer_byte(&C, i));
            putchar('\n');
        } else if (!strcmp(cmd, "words")) {
            words();
        } else if (!strcmp(cmd, "simhello")) {
            int v[6];
            sscanf(line, "%*s %d %u %u %d %d %d", &v[0], &a[0], &a[1], &v[1], &v[2], &v[3]);
            sim_hello(v[0], a[0], a[1], v[1], v[2], v[3]);
        } else if (!strcmp(cmd, "simcfg")) {
            int v[5];
            sscanf(line, "%*s %d %d %d %d %d", &v[0], &v[1], &v[2], &v[3], &v[4]);
            sim_cfg(v[0], v[1], v[2], v[3], v[4]);
        } else {
            puts("?");
        }
    }
    return 0;
}
