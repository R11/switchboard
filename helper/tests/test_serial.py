#!/usr/bin/env python3
"""Each disc opens the NetLink's UART at SB_DTE_DEFAULT (8: 14400) for its own dial, re-attaches to a call left up at
the card's dte= hint through sbdte.c's policy, and the lockstep hooks keep the UART the switchboard left.
/usr/bin/python3 -m unittest -v test_serial"""

import os
import re
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get("SB_REPO") or os.path.dirname(os.path.dirname(HERE))
PROGRAMS = ("main.c", "lobby/main.c", "linktest/main.c")
HOOKS = ("winter-heat", "bomberman", "die-hard", "guardian-heroes", "megamix", "death-tank")


def read(path):
    with open(os.path.join(REPO, path)) as f:
        return f.read()


def configs(src):
    """Each saturn_io config's lines, from SATURN_IO_DEFAULTS to its saturn_io_init."""
    return re.findall(r"saturn_io_config_t cfg = SATURN_IO_DEFAULTS;(.*?)saturn_io_init\(&cfg\)", src, re.S)


REATTACH = (("main.c", "static bool helper_boot(void)"), ("lobby/main.c", "static void connect(void)"),
            ("linktest/main.c", "static void connect(void)"))
HELLO = (("main.c", "static bool helper_hello(void)"), ("lobby/main.c", "static bool hello(int tries)"),
         ("linktest/main.c", "static bool lt_go(void)"))
REDIVIDE = "static bool link_redivide(uint16_t div)"
OK_RHS = {"SB_DTE_DEFAULT", "g_dte.div", "g_dte.div = div", "g_dte.div = SB_DTE_DEFAULT"}


def body(src, head):
    i = src.index(head)
    return src[i:src.index("\n}\n", i) + 3]


class Divisor(unittest.TestCase):
    def test_the_default_is_14400_and_the_old_constant_is_gone(self):
        m = re.search(r"^#define SB_DTE_DEFAULT (\d+)\b", read("sbdte.h"), re.M)
        self.assertEqual(int(m.group(1)), 8)
        for path in ("sbc.h",) + PROGRAMS:
            self.assertNotIn("SB_UART_DIVISOR", read(path), path)

    def test_every_config_takes_the_default_or_the_calls_divisor(self):
        n = 0
        for path in PROGRAMS:
            for cfg in configs(read(path)):
                m = re.search(r"cfg\.advanced\.fixed_baud_divisor = ([^;]+);", cfg)
                self.assertIsNotNone(m, path)
                self.assertIn(m.group(1), OK_RHS, path)
                n += 1
        self.assertEqual(n, 5)          # main.c's own call, link open, helper dial; the lobby's; the link test's

    def test_a_discs_own_dial_is_at_the_default(self):
        src = read("main.c")
        for head in ("static void own_call(", "static bool helper_dial(void)"):
            self.assertRegex(body(src, head), r"fixed_baud_divisor = (g_dte\.div = )?SB_DTE_DEFAULT;", head)
        lobby = body(read("lobby/main.c"), "static void connect(void)")
        self.assertLess(lobby.index("g_dte.div = SB_DTE_DEFAULT;"), lobby.index("link_init(SATURN_IO_MODE_DIAL"))
        lt = re.sub(r"#ifdef LT_FAST_DTE.*?#else", "", body(read("linktest/main.c"), "static bool dial(void)"), flags=re.S)
        self.assertIn("link_init(SATURN_IO_MODE_DIAL, SB_HELPER_CODE, K.ec ? init : 0, SB_DTE_DEFAULT)", lt)

    def test_the_hint_is_read_only_for_a_call_left_up_before_the_reattach(self):
        for path, head in REATTACH:
            b = body(read(path), head)
            dcd, rd, ra = b.index("saturn_io_modem_dcd() == 1"), b.index("sb_dte_read(&h);"), b.index("sb_dte_reattach(")
            self.assertLess(dcd, rd, path)
            self.assertLess(rd, ra, path)
            self.assertEqual(b.count("sb_dte_read("), 1, path)

    def test_the_hint_is_read_once_a_program(self):
        for path, head in REATTACH:
            b = body(read(path), head)
            self.assertRegex(b, r"static bool s_later;\n    bool first = !s_later;\n    s_later = true;", path)
            self.assertRegex(b, r"if \(first\) \{[^\n]*\n[^\n]*\n            if \(sb_dte_latches\(saturn_io_get_uart\(\), "
                                r"g_dte\.div\)\) sb_dte_read\(&h\);", path)

    def test_reattach_goes_through_the_policy_and_reopens_without_a_probe(self):
        for path, head in REATTACH:
            src = read(path)
            self.assertRegex(body(src, head), r"sb_dte_reattach\(hint, link_redivide, \w+, &g_dte\.div\)", path)
            r = body(src, REDIVIDE)
            self.assertRegex(r, r"(saturn_io|link)_open_at\(&a\)", path)
            self.assertNotIn("saturn_io_open()", r, path)
            self.assertIn("saturn_io_get_uart()", r, path)

    def test_a_call_left_up_by_a_failed_reattach_is_hung_up_at_the_other_divisor_too(self):
        for path, head in REATTACH:
            b = body(read(path), head)
            i = b.index("saturn_io_modem_dcd() == 1 && link_redivide(sb_dte_other(g_dte.div))")
            self.assertLess(b.index("sb_dte_reattach("), i, path)
            self.assertRegex(b[i:], r"^[^\n]*(helper_)?hang_up\(\);", path)

    def test_the_dte_line_follows_hello(self):
        for path, head in HELLO:
            b = body(read(path), head)
            self.assertLess(b.index("sbc_hello_as("), b.index("sb_dte_line("), path)

    def test_the_link_tests_serial_row_starts_at_the_default(self):
        src = read("linktest/main.c")
        m = re.search(r"k_dte_div\[\] = \{ (\w+), (\d+), (\d+),", src)
        self.assertEqual(m.groups(), ("SB_DTE_DEFAULT", "4", "3"))        # 28800 and 38400 stay for the lab
        self.assertRegex(src, r'k_dte\[\] = \{ "14400 \(div 8\)", "28800 \(div 4\)", "38400 \(div 3\)"')

    def test_no_lockstep_hook_sets_a_divisor(self):
        for path in ["patches/common/lsnet.h"] + ["patches/%s/hook.c" % h for h in HOOKS]:
            src = read(path)
            self.assertNotRegex(src, r"DLAB|\bDLL\b|\bDLM\b|LS_LCR|\bLCR\b", path)


if __name__ == "__main__":
    unittest.main()
