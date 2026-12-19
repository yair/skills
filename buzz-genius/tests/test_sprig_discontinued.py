"""Hermetic tests for buzz-host-update once sprig-latest is gone (task f01a4c52).

Block stopped publishing sprig (block/buzz cf61b4f); sprig-latest answers 404.
A temporary tree stands in for /usr/local, and `get` is replaced by a fake
GitHub, npm registry and relay. No network, no root, no live services.
Run from the skill: python3 -B -m unittest discover -s tests
"""
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error

from test_codex_acp_pair import load_updater

RELAY_URL = "https://relay.example/.well-known/buzz-relay-revision"
RELAY_A = "a" * 40
RELAY_B = "b" * 40
SPRIG_COMMIT = "f6ed6aeec4bd95675afc2a914c69a29039f9190d"


class Gone(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.u = u = load_updater(self.root)
        os.makedirs(os.path.dirname(u.CONF))
        with open(u.CONF, "w") as f:
            f.write(f"RELAY_REVISION_URL={RELAY_URL}\n")
        for comp, ident in (("sprig", SPRIG_COMMIT[:12]), ("codex-acp", "old")):
            os.makedirs(f"{u.LIB}/{comp}/{ident}")
            os.symlink(ident, f"{u.LIB}/{comp}/current")
        os.makedirs(os.path.dirname(u.STATE))
        self.write_state({"sprig_commit": SPRIG_COMMIT, "sprig_relay_revision": SPRIG_COMMIT,
                          "sprig_tarball_sha256": "t" * 64, "failures": 8, "pair": "ok"})
        self.relay = RELAY_A
        self.sprig_status = 404
        self.npm = "new"
        self.compares = []
        u.get = self.get
        self.sent = []
        u.notify = lambda subject, body: self.sent.append((subject, body))
        self.installed = []

        def adapter_install(version):
            os.makedirs(f"{u.LIB}/codex-acp/{version}")
            self.installed.append(version)
            return version
        u.adapter_install = adapter_install
        u.adapter_smoke = lambda ident: None
        self.pairs = []
        u.pair_smoke = lambda: self.pairs.append((u.current("sprig"), u.current("codex-acp"))) or True
        u.sprig_install = lambda c: self.fail("no sprig may be installed while sprig-latest is gone")
        u.kit_upgrade = lambda c, state: False  # the kit has its own tests (test_kit_self_install)
        self.argv = sys.argv
        sys.argv = ["buzz-host-update"]

    def tearDown(self):
        sys.argv = self.argv
        shutil.rmtree(self.root)

    def get(self, url, raw=False, timeout=30):
        if "/releases/download/sprig-latest/" in url:
            if self.sprig_status != 200:
                raise urllib.error.HTTPError(url, self.sprig_status, "Not Found", {}, None)
            return b"t" * 64 + b"  sprig.tar.gz\n"
        if url == RELAY_URL:
            return self.relay.encode() + b"\n"
        if "/compare/" in url:
            self.compares.append(url)
            return {"status": "behind", "ahead_by": 0, "behind_by": 117}
        if url.startswith("https://registry.npmjs.org/"):
            return {"version": self.npm}
        raise AssertionError(f"unexpected fetch: {url}")

    def write_state(self, st):
        with open(self.u.STATE, "w") as f:
            json.dump(st, f)

    def state(self):
        with open(self.u.STATE) as f:
            return json.load(f)

    def test_a1_keeps_the_installed_sprig_and_still_updates_the_adapter(self):
        u = self.u
        self.assertEqual(u.main(), 0)
        self.assertEqual(os.readlink(f"{u.LIB}/sprig/current"), SPRIG_COMMIT[:12])
        self.assertTrue(os.path.isdir(f"{u.LIB}/sprig/{SPRIG_COMMIT[:12]}"))
        self.assertEqual(self.installed, ["new"])
        self.assertEqual(os.readlink(f"{u.LIB}/codex-acp/current"), "new")
        # the pair is checked after the adapter switch and again at the end of the run
        self.assertEqual(self.pairs, [(SPRIG_COMMIT[:12], "new")] * 2)
        st = self.state()
        self.assertEqual(st["failures"], 0)  # the run that used to be the 9th failure
        self.assertIn("sprig_discontinued", st)
        self.assertEqual(st["sprig_tarball_sha256"], "t" * 64)  # the record of the installed build stays
        self.assertEqual(st["sprig_relay_revision"], SPRIG_COMMIT)

    def test_a2_without_an_installed_sprig_the_run_fails(self):
        u = self.u
        os.unlink(f"{u.LIB}/sprig/current")
        self.assertEqual(u.main(), 1)
        self.assertFalse(os.path.lexists(f"{u.LIB}/sprig/current"))
        self.assertNotIn("sprig_discontinued", self.state())
        self.assertEqual(self.state()["failures"], 9)
        self.assertEqual(os.readlink(f"{u.LIB}/codex-acp/current"), "new")  # the adapter is not held back

    def test_a3_said_once_not_on_every_run(self):
        for _ in range(4):
            self.assertEqual(self.u.main(), 0)
        self.assertEqual(len(self.sent), 1, self.sent)
        subject, body = self.sent[0]
        self.assertIn("sprig is no longer published", subject)
        self.assertIn(SPRIG_COMMIT[:12], subject)
        self.assertIn("cf61b4f", body)
        self.assertEqual(self.state()["failures"], 0)

    def test_other_errors_are_still_failures(self):
        self.sprig_status = 500
        self.assertEqual(self.u.main(), 1)
        self.assertNotIn("sprig_discontinued", self.state())
        self.assertEqual(self.sent, [])
        self.assertEqual(self.state()["failures"], 9)

    def test_the_skew_follows_the_relay_once_per_relay_commit(self):
        u = self.u
        self.assertEqual(u.main(), 0)
        self.assertEqual(u.main(), 0)
        self.assertEqual(len(self.compares), 1)
        self.assertIn(f"/compare/{RELAY_A}...{SPRIG_COMMIT}", self.compares[0])
        self.assertEqual(self.state()["sprig_skew_relay"], RELAY_A)
        self.assertIn("behind 117", self.state()["sprig_skew"])
        self.relay = RELAY_B
        self.assertEqual(u.main(), 0)
        self.assertEqual(len(self.compares), 2)
        self.assertEqual(self.state()["sprig_skew_relay"], RELAY_B)
        self.assertEqual(os.readlink(f"{u.LIB}/sprig/current"), SPRIG_COMMIT[:12])
        self.assertEqual(len(self.sent), 1)

    def test_an_unanswered_compare_is_tried_again(self):
        u = self.u
        real = self.get

        def get(url, raw=False, timeout=30):
            if "/compare/" in url:
                self.compares.append(url)
                raise OSError("rate limited")
            return real(url, raw, timeout)
        u.get = get
        self.assertEqual(u.main(), 0)
        self.assertIn(": unknown (", self.state()["sprig_skew"])
        self.assertNotIn("sprig_skew_relay", self.state())
        u.get = self.get
        self.assertEqual(u.main(), 0)
        self.assertEqual(len(self.compares), 2)
        self.assertEqual(self.state()["sprig_skew_relay"], RELAY_A)

    def test_an_install_records_its_skew_only_when_measured(self):
        """review F1: the install path keeps the same rule as the discontinued one"""
        u = self.u
        state = {}
        u.get = lambda url, raw=False, timeout=30: (_ for _ in ()).throw(OSError("rate limited"))
        u.record_skew(state, RELAY_A, SPRIG_COMMIT)
        self.assertIn(": unknown (", state["sprig_skew"])
        self.assertNotIn("sprig_skew_relay", state)
        u.get = self.get
        u.record_skew(state, RELAY_A, SPRIG_COMMIT)
        self.assertEqual(state["sprig_skew_relay"], RELAY_A)
        self.assertIn("behind 117", state["sprig_skew"])

    def test_coming_back_is_followed_again(self):
        u = self.u
        self.assertEqual(u.main(), 0)
        self.assertIn("sprig_discontinued", self.state())
        self.sprig_status = 200  # the same build as installed: nothing to do, and no longer gone
        self.assertEqual(u.main(), 0)
        self.assertNotIn("sprig_discontinued", self.state())
        self.sprig_status = 404  # gone a second time: said again
        self.assertEqual(u.main(), 0)
        self.assertEqual(len(self.sent), 2)

    def test_a_dry_run_says_it_and_touches_nothing(self):
        u = self.u
        sys.argv = ["buzz-host-update", "--dry-run"]
        before = self.state()
        self.assertEqual(u.main(), 0)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.installed, [])


if __name__ == "__main__":
    unittest.main()
