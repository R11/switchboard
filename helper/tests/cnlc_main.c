/* cnlc_main.c - nlc.c on the host for test_dial: a scripted modem behind saturn_io_read_raw/write_raw.
 *   cnlc_main reset MODE     runs nlc_modem_reset; prints each command line sent, then "atz R at_ok B s S"
 *   (S: seconds on the clock when ATZ went out)
 *   cnlc_main text MODE CMD MAX   runs nlc_cmd_text (text cut to MAX); prints "R info <info>" and the text
 * MODE: ok (OK to every line), echo (echo, then OK), silent-at (no answer to a bare AT, OK otherwise), late-at (the
 * first two bare ATs unanswered), stats (two lines and a *NL line before the OK). */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <saturn_io/net.h>

#include "nlc.h"

uint32_t g_frames, g_fps = 60;
void tick_quiet(void) { g_frames++; }
bool before(uint32_t deadline) { return (int32_t)(g_frames - deadline) < 0; }
int saturn_io_modem_dcd(void) { return 0; }

static const char* mode;
static char line[128], reply[256];
static int line_n, reply_n, reply_at, ats;
static uint32_t atz_at;

int saturn_io_write_raw(const uint8_t* buf, int len)
{
    for (int i = 0; i < len; i++) {
        if (buf[i] != '\r') {
            if (line_n < (int)sizeof(line) - 1) line[line_n++] = (char)buf[i];
            continue;
        }
        line[line_n] = '\0';
        line_n = 0;
        printf("%s\n", line);
        reply_n = reply_at = 0;
        if (!strcmp(line, "ATZ")) atz_at = g_frames;
        bool mute = !strcmp(line, "AT") && (!strcmp(mode, "silent-at") || (!strcmp(mode, "late-at") && ats++ < 2));
        if (!strcmp(mode, "echo")) reply_n = snprintf(reply, sizeof(reply), "%s\r", line);
        if (!strcmp(mode, "stats"))
            reply_n = snprintf(reply, sizeof(reply), "\r\nTX 1234 RX 5678\r\n*NL1: 14400 LAPM\r\nRETRAINS 2\r\n");
        if (!mute)
            reply_n += snprintf(reply + reply_n, sizeof(reply) - (size_t)reply_n, "\r\nOK\r\n");
    }
    return len;
}

int saturn_io_read_raw(uint8_t* buf, int max)
{
    int n = 0;
    while (n < max && reply_at < reply_n) buf[n++] = (uint8_t)reply[reply_at++];
    return n;
}

int main(int argc, char** argv)
{
    bool at_ok = false;
    if (argc == 5 && !strcmp(argv[1], "text")) {
        char info[64], text[256];
        int max = atoi(argv[4]);
        mode = argv[2];
        nlc_result_t r = nlc_cmd_text(argv[3], info, sizeof(info), text, max < (int)sizeof(text) ? max : 256);
        printf("%d info %s\n%s", (int)r, info, text);
        return 0;
    }
    if (argc != 3 || strcmp(argv[1], "reset")) return 2;
    mode = argv[2];
    nlc_result_t r = nlc_modem_reset(&at_ok);
    printf("atz %d at_ok %d s %u\n", (int)r, (int)at_ok, (unsigned)(atz_at / g_fps));
    return 0;
}
