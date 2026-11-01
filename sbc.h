/* sbc.h - the switchboard's control channel to its helper (notes/design.md sections 2 and 4).
 * Talks through saturn_io_read_raw/write_raw on a call to SB_HELPER_CODE. */

#ifndef SBC_H
#define SBC_H

#include <stdbool.h>
#include <stdint.h>

#define SB_HELPER_CODE "7926"     /* plain digits only: an unconfigured #..# would be matchmaking */
#define SB_VERSION     1
#define SB_CAPS        0x00000003u

enum { SB_T_HELLO = 0x01, SB_T_WELCOME = 0x02, SB_T_BYE = 0x03, SB_T_SET_NAME = 0x10, SB_T_MY_GAME = 0x11,
       SB_T_POLL = 0x12, SB_T_STATE = 0x13, SB_T_OK = 0x7E, SB_T_ERROR = 0x7F };

enum { SB_E_NONE = 0, SB_E_VERSION = 1, SB_E_BAD_NAME = 2, SB_E_NEED_HELLO = 3, SB_E_BAD_BODY = 4,
       SB_E_STORE = 5, SB_E_NO_ANSWER = 0x100, SB_E_CALL_ENDED = 0x101 };

/* Why the last request failed: an SB_E_* (helper ERROR code, no answer, or the call ended). */
extern int sbc_error;

/* 1.2 s of silence then 8 x A5: the re-attach marker, sent before HELLO on a call left up. */
void sbc_reattach_marker(void);

/* HELLO -> WELCOME; name_out gets the stored name ("" if none). */
bool sbc_hello(uint32_t game, const char* title, char name_out[13]);
bool sbc_set_name(const char* name);
bool sbc_my_game(uint32_t game, const char* title);
bool sbc_poll(void);
void sbc_bye(uint8_t reason);

#endif
