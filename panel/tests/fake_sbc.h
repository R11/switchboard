#ifndef FAKE_SBC_H
#define FAKE_SBC_H

#include "sbc.h"

typedef struct {
    sb_state_t st;            /* the helper's whole STATE; polls page it out SB_PAGE rows at a time */
    sb_games_t games;
    int        poll_ret;      /* 0 or 1: STATE; 2 START; 3 LOAD */
    int        poll_fail, ok, pick_ret, pick_error, polls;
    sb_start_t start;
    sb_load_t  load;
    char       log[2048];     /* every call, ';'-separated */
} fake_t;

extern fake_t fake;

void fake_reset(void);
sb_peer_t* fake_peer(uint8_t idx, const char* name, uint8_t where, uint32_t game);
void fake_game(uint32_t id, uint8_t flags, const char* title);

#endif
