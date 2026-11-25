/* nlc.c - AT*NL client (see nlc.h). */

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

nlc_result_t nlc_cmd(const char* cmd, char* info, int info_max)
{
    char line[200];
    int n = 0;
    uint8_t buf[32];
    uint32_t deadline;

    if (info && info_max > 0) info[0] = '\0';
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
    bool ok = nlc_cmd("AT", 0, 0) == NLC_OK;
    if (at_ok) *at_ok = ok;
    return nlc_cmd("ATZ", 0, 0);
}

static uint32_t hex_field(const char** p)
{
    uint32_t v = 0;
    for (;;) {
        char c = **p;
        int d = (c >= '0' && c <= '9') ? c - '0' : (c >= 'A' && c <= 'F') ? c - 'A' + 10 :
                (c >= 'a' && c <= 'f') ? c - 'a' + 10 : -1;
        if (d < 0) break;
        v = (v << 4) | (uint32_t)d;
        (*p)++;
    }
    if (**p == ',') (*p)++;
    return v;
}

/* Reads "<name>" and the comma after it; returns the position after both. */
static const char* quoted(const char* p, char out[13])
{
    int n = 0;
    if (*p == '"') p++;
    while (*p && *p != '"') { if (n < 12) out[n++] = *p; p++; }
    out[n] = '\0';
    if (*p == '"') p++;
    if (*p == ',') p++;
    return p;
}

bool nlc_version(void)
{
    char info[24];
    if (nlc_cmd("AT*NLV?", info, sizeof(info)) != NLC_OK || !info[0]) return false;
    const char* p = info;
    return hex_field(&p) >= 2;
}

bool nlc_status(nlc_status_t* st)
{
    char info[180];
    if (nlc_cmd("AT*NLS?", info, sizeof(info)) != NLC_OK || !info[0]) return false;
    const char* p = info;
    memset(st, 0, sizeof(*st));
    st->link = (int)hex_field(&p);
    st->held = (int)hex_field(&p);
    st->match = hex_field(&p);
    int n = (int)hex_field(&p);
    for (int i = 0; i < n && *p; i++) {
        nlc_peer_t pe;
        pe.state = (int)hex_field(&p);
        pe.game = hex_field(&p);
        pe.ready = hex_field(&p) != 0;
        p = quoted(p, pe.name);
        if (st->npeers < NLC_MAX_PEERS) st->peer[st->npeers++] = pe;
    }
    return true;
}

bool nlc_get_name(char out[13])
{
    char info[24];
    out[0] = '\0';
    if (nlc_cmd("AT*NLN?", info, sizeof(info)) != NLC_OK || !info[0]) return false;
    quoted(info, out);
    return true;
}

bool nlc_set_name(const char* name)
{
    char cmd[24] = "AT*NLN=";
    strncat(cmd, name, 12);
    return nlc_cmd(cmd, 0, 0) == NLC_OK;
}

bool nlc_report_game(uint32_t id)
{
    char cmd[20] = "AT*NLG=";
    int n = (int)strlen(cmd);
    for (int s = 28; s >= 0; s -= 4) cmd[n++] = "0123456789ABCDEF"[(id >> s) & 0xF];
    cmd[n] = '\0';
    return nlc_cmd(cmd, 0, 0) == NLC_OK;
}

bool nlc_set_ready(bool on)
{
    return nlc_cmd(on ? "AT*NLR=1" : "AT*NLR=0", 0, 0) == NLC_OK;
}
