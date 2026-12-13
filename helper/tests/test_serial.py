#!/usr/bin/env python3
"""Every disc opens the NetLink's UART at one divisor, sbc.h's SB_UART_DIVISOR (8: 14400), and the lockstep hooks keep
the UART the switchboard left. /usr/bin/python3 -m unittest -v test_serial"""

import os
import re
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get("SB_REPO") or os.path.dirname(os.path.dirname(HERE))
PROGRAMS = ("main.c", "lobby/main.c", "linktest/main.c")
HOOKS = ("winter-heat", "bomberman", "die-hard", "guardian-heroes", "megamix", "death-tank", "fighting-vipers")


def read(path):
    with open(os.path.join(REPO, path)) as f:
        return f.read()


def configs(src):
    """Each saturn_io config's lines, from SATURN_IO_DEFAULTS to its saturn_io_init."""
    return re.findall(r"saturn_io_config_t cfg = SATURN_IO_DEFAULTS;(.*?)saturn_io_init\(&cfg\)", src, re.S)


class Divisor(unittest.TestCase):
    def test_the_shared_divisor_is_14400(self):
        m = re.search(r"^#define SB_UART_DIVISOR (\d+)\b", read("sbc.h"), re.M)
        self.assertIsNotNone(m)
        self.assertEqual(int(m.group(1)), 8)

    def test_every_config_pins_the_shared_divisor(self):
        n = 0
        for path in PROGRAMS:
            src = read(path)
            for cfg in configs(src):
                n += 1
                plain = re.sub(r"#ifdef LT_FAST_DTE.*?#else", "", cfg, flags=re.S)
                self.assertIn("cfg.advanced.fixed_baud_divisor = SB_UART_DIVISOR;", plain, path)
        self.assertEqual(n, 5)          # main.c's own call, link open, helper dial; the lobby's; the link test's

    def test_the_link_tests_serial_row_starts_at_the_shared_divisor(self):
        src = read("linktest/main.c")
        m = re.search(r"k_dte_div\[\] = \{ (\w+), (\d+), (\d+),", src)
        self.assertEqual(m.groups(), ("SB_UART_DIVISOR", "4", "3"))       # 28800 and 38400 stay for the lab
        self.assertRegex(src, r'k_dte\[\] = \{ "14400 \(div 8\)", "28800 \(div 4\)", "38400 \(div 3\)"')

    def test_no_lockstep_hook_sets_a_divisor(self):
        for path in ["patches/common/lsnet.h"] + ["patches/%s/hook.c" % h for h in HOOKS]:
            src = read(path)
            self.assertNotRegex(src, r"DLAB|\bDLL\b|\bDLM\b|LS_LCR|\bLCR\b", path)


if __name__ == "__main__":
    unittest.main()
