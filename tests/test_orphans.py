"""Orphan-cluster detection and reaping against a synthetic process table."""
from __future__ import annotations

import os
import signal
import unittest
from unittest import mock

from ram_manager import orphans

UID = os.getuid()
CMD = "/Users/me/.npm/bin/node mcp-server --stdio"


def proc(pid, ppid=1, uid=UID, args=CMD, age=3600, rss=10 * 1024**2):
    return {"pid": pid, "ppid": ppid, "uid": uid, "rssBytes": rss,
            "ageSeconds": age, "args": args}


def table():
    return [
        proc(101, age=9000), proc(102, age=5000), proc(103, age=60),
        proc(201, ppid=101, args="/Users/me/bin/helper"),  # child of a member
        proc(301, args="/Users/me/bin/single"),             # lone orphan
        proc(401, uid=UID + 1), proc(402, uid=UID + 1),     # someone else's
        proc(403, uid=UID + 1),
        proc(501, args="/usr/libexec/thing"), proc(502, args="/usr/libexec/thing"),
        proc(503, args="/usr/libexec/thing"),               # system binaries
        proc(601, ppid=55), proc(602, ppid=55), proc(603, ppid=55),  # has parent
    ]


class FindClustersTests(unittest.TestCase):
    def setUp(self):
        patches = [
            mock.patch.object(orphans, "_snapshot", side_effect=table),
            mock.patch.object(orphans, "_launchd_managed_pids",
                              return_value=frozenset()),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_only_the_leaked_cluster_is_reported(self):
        clusters = orphans.find_clusters()
        self.assertEqual(len(clusters), 1)
        cluster = clusters[0]
        self.assertEqual(cluster["pids"], [101, 102, 103])
        self.assertEqual(cluster["descendantCount"], 1)
        self.assertEqual(cluster["label"], "node · mcp-server")
        self.assertEqual(cluster["oldestAgeSeconds"], 9000)
        self.assertEqual(cluster["rssBytes"], 4 * 10 * 1024**2)

    def test_launchd_managed_processes_are_excluded(self):
        with mock.patch.object(orphans, "_launchd_managed_pids",
                               return_value=frozenset({101})):
            self.assertEqual(orphans.find_clusters(), [])

    def test_kill_cluster_signals_children_first(self):
        cluster_id = orphans.find_clusters()[0]["id"]
        with mock.patch.object(orphans.os, "kill") as kill:
            result = orphans.kill_cluster(cluster_id)
        order = [c.args[0] for c in kill.call_args_list]
        self.assertEqual(order, [201, 101, 102, 103])
        self.assertEqual(result["signal"], "SIGTERM")

    def test_keep_newest_spares_youngest_process(self):
        cluster_id = orphans.find_clusters()[0]["id"]
        with mock.patch.object(orphans.os, "kill") as kill:
            orphans.kill_cluster(cluster_id, keep_newest=True, force=True)
        targets = {c.args[0] for c in kill.call_args_list}
        self.assertNotIn(103, targets)
        self.assertTrue(all(c.args[1] == signal.SIGKILL
                            for c in kill.call_args_list))

    def test_label_names_the_script_behind_an_interpreter(self):
        cases = {
            "/bin/sh /tmp/x/fake-mcp-server.sh 900": "sh · fake-mcp-server.sh",
            "/opt/homebrew/bin/python3.12 -u /srv/mcp/main.py": "python3.12 · main.py",
            "/usr/local/bin/npx -y @scope/server-github": "npx · @scope/server-github",
            "/Users/me/bin/helper --flag": "helper",
            "/opt/homebrew/bin/node": "node",
            "": "?",
        }
        for args, expected in cases.items():
            with self.subTest(args=args):
                self.assertEqual(orphans._label(args), expected)

    def test_unknown_cluster_is_rejected(self):
        with mock.patch.object(orphans.os, "kill") as kill, \
             self.assertRaises(orphans.OrphanError):
            orphans.kill_cluster("deadbeefdeadbeef")
        kill.assert_not_called()


if __name__ == "__main__":
    unittest.main()
