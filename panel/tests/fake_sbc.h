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
    sb_rooms_t rooms;         /* ROOMS and ROOM as the helper has them; gens bump with fake_rooms_changed */
    sb_room_t  room;
    int        room_ret, room_error;   /* sbc_room_do's answer: >= 0 the OK arg, -1 refused with room_error */
    char       log[2048];     /* every call, ';'-separated */
} fake_t;

extern fake_t fake;

void fake_reset(void);
sb_peer_t* fake_peer(uint8_t idx, const char* name, uint8_t where, uint32_t game);
void fake_game(uint32_t id, uint8_t flags, const char* title);
void fake_rooms_on(void);     /* the helper has SB_CAP_ROOMS */
sb_room_entry_t* fake_room(uint8_t handle, uint8_t flags, uint32_t game, uint8_t seats, const char* host, uint8_t host_idx);
sb_member_t* fake_member(uint8_t idx, uint8_t seat, uint8_t flags, const char* name);
void fake_rooms_changed(void);

#endif
