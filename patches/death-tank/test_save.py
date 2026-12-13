#!/usr/bin/env python3
"""The online disc's save, on the host: mkonline.py stages the save mkdt.py names, where hook.c keeps it, and the block
sits between the game's bss and the RAM hook_boot zeroes.
  /usr/bin/python3 -m unittest -v test_save"""

import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))
sys.path.insert(0, str(HERE))
import mkdt  # noqa: E402
import mkonline  # noqa: E402
import onlinesave  # noqa: E402

GAME_BSS_END = 0x060E5AC8           # crt0's bss end; nothing of the game's lies above it


def hook_define(name):
    return int(re.search(r"#define %s\s+(0x[0-9A-Fa-f]+)" % name, (HERE / "hook.c").read_text()).group(1), 16)


def hook_zeroes_from():
    return int(re.search(r"zero\(\(unsigned long \*\)(0x[0-9A-Fa-f]+), \(unsigned long \*\)0x06100000",
                         (HERE / "hook.c").read_text()).group(1), 16)


class Save(unittest.TestCase):
    def test_the_switchboard_stages_the_save_mkdt_names_where_the_hook_keeps_it(self):
        args = mkonline.GAMES["SBTANK"].args
        name, at, size = args[args.index("--save") + 1].split(":")
        self.assertEqual(name.encode(), mkdt.SAVE_NAME)
        self.assertEqual(int(at, 16), hook_define("LS_SAVE_AT"))
        self.assertEqual(int(size, 16), hook_define("LS_SAVE_MAX"))

    def test_the_online_name_is_not_the_retail_one_and_fits_it(self):
        self.assertNotEqual(mkdt.SAVE_NAME, mkdt.RETAIL_SAVE)
        blob = bytearray(b"x" + mkdt.RETAIL_SAVE + b"\0stats\0")
        onlinesave.rename(blob, 1, mkdt.RETAIL_SAVE, mkdt.SAVE_NAME)
        self.assertEqual(bytes(blob), b"x" + mkdt.SAVE_NAME + b"\0stats\0")

    def test_the_block_lies_above_the_game_and_below_the_zeroed_ram(self):
        at = hook_define("LS_SAVE_AT")
        self.assertEqual(at % 4, 0)                             # lssave.h reads the date stamp as one long
        self.assertGreaterEqual(at, GAME_BSS_END)
        self.assertLessEqual(at + 8 + 36 + hook_define("LS_SAVE_MAX"), hook_zeroes_from())


if __name__ == "__main__":
    unittest.main()
