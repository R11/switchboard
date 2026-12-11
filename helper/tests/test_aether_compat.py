#!/usr/bin/env python3
"""Aether's Card Manager reads AETHER_COMPAT from the installed helper; the version floors stay where Aether expects them."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import sbhelper as sb


class AetherCompat(unittest.TestCase):
    def test_compat_pinned(self):
        self.assertEqual(sb.AETHER_COMPAT, 1)

    def test_version_floors(self):
        self.assertGreaterEqual(sb.VERSION, sb.DTE_HELPER_VERSION)
        self.assertEqual(sb.DTE_HELPER_VERSION, 8)        # Aether's per-console divisor updates a DreamPi below it
        self.assertLessEqual(sb.MIN_SATURN_VERSION, 5)
        self.assertLessEqual(sb.LOBBY_SATURN_VERSION, 5)


if __name__ == "__main__":
    unittest.main()
