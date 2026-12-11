/* Host stand-in for saturn-io's uart.h: register access goes to clab_main.c's fake UART. */
#ifndef SATURN_IO_UART_H
#define SATURN_IO_UART_H
#include <stdint.h>
typedef struct saturn_uart16550 { uint32_t base, stride; uint8_t retail_quirk; } saturn_uart16550_t;
uint8_t saturn_uart_reg_read(const saturn_uart16550_t* uart, int reg);
void saturn_uart_reg_write(const saturn_uart16550_t* uart, int reg, uint8_t val);
#define SATURN_UART_RBR 0
#define SATURN_UART_THR 0
#define SATURN_UART_DLL 0
#define SATURN_UART_DLM 1
#define SATURN_UART_LCR 3
#define SATURN_UART_LSR 5
#define SATURN_UART_MSR 6
#define SATURN_UART_LSR_DR   0x01
#define SATURN_UART_LSR_OE   0x02
#define SATURN_UART_LSR_PE   0x04
#define SATURN_UART_LSR_FE   0x08
#define SATURN_UART_LSR_BI   0x10
#define SATURN_UART_LSR_THRE 0x20
#define SATURN_UART_MSR_CTS  0x10
#define SATURN_UART_MSR_DCD  0x80
#endif
