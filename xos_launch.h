/* xos_launch.h - leave the machine as XBAND OS does and enter the game.
 * Contract: notes/h7-handover.md. */

#ifndef XOS_LAUNCH_H
#define XOS_LAUNCH_H

#include <stdbool.h>
#include <stdint.h>

#define XOS_LIB_ADDR    0x06002F00u
#define XOS_RECORD_SIZE 0x80u
/* A local-game launch leaves the library untouched (its own default record) and the seed in a mailbox for the
 * game's hook: this address unless the payload names another, the session seed in the word before it. */
#define XOS_LOCAL_SEED  0x06005FFCu

typedef struct {
    const uint8_t* lib;  uint32_t lib_size;   /* GAMEINFO's network library */
    const uint8_t* ip;   uint32_t ip_size;    /* the game's IP file */
    const uint8_t* fld;  uint32_t fld_size;   /* FLD_KNL.BIN */
    uint32_t    game_id;
    uint32_t    seed;
    uint16_t    dir_fid;                      /* CD block FID of the game directory */
    uint8_t     track;                        /* XBMAP gameTrackNumber */
    bool        master;                       /* this machine dialled */
    const char* local_name;
    const char* remote_name;
    const char* redial_cmd;                   /* master: dial command, else NULL */
    const char* init_cmd;                     /* the role's modem init line */
    bool        keep_call;                    /* the game must not hang up on exit (a helper call) */
    bool        local_game;                   /* no session record: a patched game talks to the helper */
    uint32_t    mailbox;                      /* local_game: seed here, session_seed at mailbox - 4 */
    uint32_t    session_seed;
    uint32_t    save_addr;                    /* local_game: the shared save block for the hook (0: none) */
    const uint8_t* save;                      /* BupDir then data; NULL: this session has no shared save */
    int         save_len;
    bool        save_own;                     /* the save is this console's own: the host's, which its game writes */
} xos_launch_t;

/* Builds the 0x80-byte session record into rec (exactly what lands at 0x06002F00). */
void xos_build_record(const xos_launch_t* p, uint8_t rec[XOS_RECORD_SIZE],
                      uint32_t redial_addr, uint32_t init_addr);

/* Must be called with the call online and no interrupt handler of ours installed. */
void xos_launch(const xos_launch_t* p) __attribute__((noreturn));

#endif
