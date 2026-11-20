/* Host stand-in for saturn-io's net.h: the three calls sbc.c makes, served by csbc_main.c. */
#ifndef SATURN_IO_NET_H
#define SATURN_IO_NET_H
#include <stdint.h>
int saturn_io_read_raw(uint8_t* buf, int max);
int saturn_io_write_raw(const uint8_t* buf, int len);
int saturn_io_modem_dcd(void);
#endif
