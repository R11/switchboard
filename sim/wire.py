"""Bytes into a Saturn: today's bundles and the change coding the edge model assumes."""

FIFO = 16                       # the UART FIFO the hook reads
WINDOW_FIELDS = 1.5             # helper LS_FIFO_WIN_S: never more than FIFO bytes in any 1.5 fields
SPAN = 4                        # A7 | frame | count | chk: up to 255 bundles equal to the one before
SPAN_MAX = 255
UP_PACKET = {1: 6, 2: 7}        # A4 | run | pad | info | lead | chk


def ls_down_size(prev, row, width):
    """Today's bundle: A5 | frame | mask (two bytes past 8 seats) | changed pads | chk."""
    k = sum(1 for a, b in zip(prev, row) if a != b)
    return 4 + (len(row) > 8) + k * width


def toggles(prev, row, sync=(0xFF, 0xFFFF)):
    """Buttons that changed, over every seat; reaching or leaving the sync pad is one change (its own code)."""
    n = 0
    for a, b in zip(prev, row):
        if a != b:
            n += 1 if a in sync or b in sync else bin(a ^ b).count("1")
    return n


def change_size(changes_now, changes_back):
    """A change-coded packet: sync | frame | frames | chk, then the changes per frame; changes_back repeats the last k."""
    n = 4
    for c in (changes_now,) + tuple(changes_back):
        if c:
            n += 1 + c
    return n
