/* nlc.c - modem command lines (see nlc.h). */

#include <string.h>

#include <saturn_io/net.h>

#include "nlc.h"

bool nlc_saw_no_carrier;

static bool word(const char* l, const char* w)
{
    size_t n = strlen(w);
    return strncmp(l, w, n) == 0 && (l[n] == '\0' || l[n] == ' ');
}

static nlc_result_t classify(const char* l)
{
    if (word(l, "OK") || strcmp(l, "0") == 0) return NLC_OK;
    if (word(l, "ERROR") || strcmp(l, "4") == 0) return NLC_ERROR;
    if (word(l, "CONNECT") || strcmp(l, "1") == 0) return NLC_CONNECT;
    if (word(l, "NO CARRIER") || strcmp(l, "3") == 0) return NLC_NO_CARRIER;
    return NLC_NONE;
}

void nlc_drain(void)
{
    uint8_t b[32];
    while (saturn_io_read_raw(b, sizeof(b)) > 0) {}
}

static void quiet(uint32_t frames)
{
    uint32_t end = g_frames + frames;
    while (before(end)) { tick_quiet(); nlc_drain(); }
}

void nlc_escape(void)
{
    quiet(g_fps * 13u / 10u);
    saturn_io_write_raw((const uint8_t*)"+++", 3);
    quiet(g_fps * 13u / 10u);
}

static void keep(char* text, int text_max, int* at, const char* line)
{
    for (const char* p = line; *p && *at < text_max - 2; ) text[(*at)++] = *p++;
    if (*at < text_max - 1) text[(*at)++] = '\n';
    text[*at] = '\0';
}

nlc_result_t nlc_cmd(const char* cmd, char* info, int info_max)
{
    return nlc_cmd_text(cmd, info, info_max, 0, 0);
}

nlc_result_t nlc_cmd_text(const char* cmd, char* info, int info_max, char* text, int text_max)
{
    char line[200];
    int n = 0, at = 0;
    uint8_t buf[32];
    uint32_t deadline;

    if (info && info_max > 0) info[0] = '\0';
    if (text && text_max > 0) text[0] = '\0';
    nlc_saw_no_carrier = false;
    nlc_drain();
    saturn_io_write_raw((const uint8_t*)cmd, (int)strlen(cmd));
    saturn_io_write_raw((const uint8_t*)"\r", 1);
    deadline = g_frames + 2u * g_fps;
    while (before(deadline)) {
        tick_quiet();
        int got = saturn_io_read_raw(buf, sizeof(buf));
        for (int i = 0; i < got; i++) {
            char c = (char)buf[i];
            if (c != '\r' && c != '\n') {
                if (n < (int)sizeof(line) - 1 && c != 0) line[n++] = c;
                continue;
            }
            if (n == 0) continue;
            line[n] = '\0';
            n = 0;
            if (text && text_max > 1) keep(text, text_max, &at, line);
            const char* colon = strstr(line, ": ");
            if (strncmp(line, "*NL", 3) == 0 && colon) {
                if (info && info_max > 0) {
                    strncpy(info, colon + 2, (size_t)info_max - 1);
                    info[info_max - 1] = '\0';
                }
                continue;
            }
            nlc_result_t r = classify(line);
            if (r == NLC_NO_CARRIER) { nlc_saw_no_carrier = true; continue; }   /* may predate the command */
            if (r != NLC_NONE) return r;
        }
    }
    return nlc_saw_no_carrier ? NLC_NO_CARRIER : NLC_NONE;
}

nlc_result_t nlc_modem_reset(bool* at_ok)
{
    uint32_t end = g_frames + NLC_AT_WAIT_SECS * g_fps;
    bool ok;
    while (!(ok = nlc_cmd("AT", 0, 0) == NLC_OK) && before(end)) quiet(g_fps / 2u);
    if (at_ok) *at_ok = ok;
    return nlc_cmd("ATZ", 0, 0);
}
