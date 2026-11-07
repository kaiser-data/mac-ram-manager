"""Pure-parsing tests: no system calls, run anywhere."""
from __future__ import annotations

import unittest
from unittest import mock

from ram_manager import memstats, orphans

VM_STAT = """\
Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                               10000.
Pages active:                            200000.
Pages speculative:                         1000.
Pages wired down:                         50000.
Pages purgeable:                           2000.
File-backed pages:                        80000.
Anonymous pages:                         300000.
Pages occupied by compressor:             40000.
Swapins:                                    12.
Swapouts:                                   34.
"""
PAGE = 16384


class VmStatTests(unittest.TestCase):
    def test_parses_page_size_and_counters(self):
        page_size, counters = memstats._parse_vm_stat(VM_STAT)
        self.assertEqual(page_size, PAGE)
        self.assertEqual(counters["Pages free"], 10000)
        self.assertEqual(counters["Swapouts"], 34)

    def test_empty_output_raises(self):
        with self.assertRaises(memstats.CollectorError):
            memstats._parse_vm_stat("garbage")

    def test_get_memory_mirrors_activity_monitor_model(self):
        def fake_run(argv):
            return VM_STAT

        with mock.patch.object(memstats, "_run", side_effect=fake_run), \
             mock.patch.object(memstats, "_sysctl", return_value=str(64 * 1024**3)):
            mem = memstats.get_memory()
        app = (300000 - 2000) * PAGE
        self.assertEqual(mem["appBytes"], app)
        self.assertEqual(mem["usedBytes"], app + 50000 * PAGE + 40000 * PAGE)
        self.assertEqual(mem["cachedBytes"], (80000 + 2000) * PAGE)
        self.assertEqual(mem["freeBytes"], (10000 + 1000) * PAGE)


class SwapAndPressureTests(unittest.TestCase):
    def test_swap_usage(self):
        raw = "total = 2048.00M  used = 512.50M  free = 1535.50M  (encrypted)"
        with mock.patch.object(memstats, "_sysctl", return_value=raw):
            swap = memstats.get_swap()
        self.assertEqual(swap["totalBytes"], 2048 * 1024 * 1024)
        self.assertEqual(swap["usedBytes"], int(512.5 * 1024 * 1024))

    def test_swap_unparseable_raises(self):
        with mock.patch.object(memstats, "_sysctl", return_value="nope"), \
             self.assertRaises(memstats.CollectorError):
            memstats.get_swap()

    def test_pressure_falls_back_to_normal(self):
        with mock.patch.object(memstats, "_sysctl",
                               side_effect=memstats.CollectorError("x")):
            self.assertEqual(memstats.get_pressure()["label"], "normal")
        with mock.patch.object(memstats, "_sysctl", return_value="4"):
            self.assertEqual(memstats.get_pressure()["label"], "critical")


class GroupNameTests(unittest.TestCase):
    def test_app_bundle_helpers_fold_into_app(self):
        path = ("/Applications/Google Chrome.app/Contents/Frameworks/x/"
                "Google Chrome Helper (Renderer).app/Contents/MacOS/"
                "Google Chrome Helper (Renderer)")
        self.assertEqual(memstats._group_name(path), "Google Chrome")

    def test_plain_binary_uses_basename(self):
        self.assertEqual(memstats._group_name("/usr/local/bin/node"), "node")


class EtimeTests(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(orphans._parse_etime("05:07"), 307)
        self.assertEqual(orphans._parse_etime("02:05:07"), 7507)
        self.assertEqual(orphans._parse_etime("3-02:05:07"), 3 * 86400 + 7507)
        self.assertEqual(orphans._parse_etime("bogus"), 0)


if __name__ == "__main__":
    unittest.main()
