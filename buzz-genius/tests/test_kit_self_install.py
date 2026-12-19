"""Hermetic tests for buzz-host-update installing the kit itself (task 3783896c, golem plan 0109).

A temporary tree stands in for /usr/local and /var/lib/buzz-host, and a local
bare repository stands in for github.com/yair/skills. Its kit carries a
stand-in buzz-host-install (STAND_IN below) that installs one file,
host/payload, and writes the stamp as the real one does, and that the payload
can make fail: the updater runs it exactly as it runs the real one. No
network, no root, no live services.
Run from the skill: python3 -B -m unittest discover -s tests
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from test_codex_acp_pair import load_updater

NODE = os.uname().nodename

# The kit's installer in the test repository: installs host/payload as
# usr/local/sbin/payload under the test root and writes the stamp. A payload
# with BREAK-INSTALL is copied and then fails the install (a half-done
# install); one with BREAK-CHECK installs but fails --check.
STAND_IN = r"""#!/usr/bin/env bash
set -eu
T=$BUZZ_HOST_TEST_ROOT
here=$(cd "$(dirname "$0")" && pwd)
dst=$T/usr/local/sbin/payload
if [ "${1:-}" = --check ]; then
  grep -q BREAK-CHECK "$here/payload" && { echo "DIFFERS $dst"; exit 1; }
  cmp -s "$here/payload" "$dst" && echo "ok      $dst" || { echo "DIFFERS $dst"; exit 1; }
  exit 0
fi
mkdir -p "$T/usr/local/sbin" "$T/usr/local/lib/buzz"
cp "$here/payload" "$dst"
grep -q BREAK-INSTALL "$here/payload" && { echo "missing prerequisite: something" >&2; exit 1; }
ack=$(sed -n 's/^\([A-Za-z0-9._-]*\):.*/"\1"/p' "$here/manual-steps" 2>/dev/null | paste -sd, -)
printf '{"commit": "%s", "manual_ack": [%s]}\n' "${BUZZ_KIT_COMMIT}" "$ack" > "$T/usr/local/lib/buzz/kit.json"
"""


def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.org",
                           "-c", "init.defaultBranch=main", *args],
                          cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


class Kit(unittest.TestCase):
    def setUp(self):
        self.umask = os.umask(0o022)  # as root's under systemd; a user's 002 makes the clone group-writable
        self.root = tempfile.mkdtemp()
        self.u = u = load_updater(self.root + "/t")
        # "github": a bare repository and a working copy that commits to it
        self.origin = self.root + "/origin.git"
        self.work = self.root + "/work"
        git(self.root, "init", "--quiet", "--bare", self.origin)
        git(self.root, "clone", "--quiet", self.origin, self.work)
        self.write("buzz-genius/host/buzz-host-install", STAND_IN)
        self.commit("buzz-genius/host/payload", "v1\n")
        self.first = self.head()
        # the host: settings, the root-owned clone, and a kit installed at the first commit
        os.makedirs(os.path.dirname(u.CONF))
        with open(u.CONF, "w") as f:
            f.write(f"KIT_SOURCE_URL={self.origin}\n")
        os.makedirs(os.path.dirname(u.KIT_SRC))
        git(self.root, "clone", "--quiet", self.origin, u.KIT_SRC)
        # the first kit, installed the way a host admin does it once by hand
        subprocess.run(["bash", u.KIT_SRC + "/buzz-genius/host/buzz-host-install"], check=True,
                       env=dict(os.environ, BUZZ_HOST_TEST_ROOT=u.KIT_SRC.rsplit("/var/lib/", 1)[0],
                                BUZZ_KIT_COMMIT=self.first))
        self.assertEqual((self.installed(), self.payload()), (self.first, "v1\n"))
        for comp in ("sprig", "codex-acp"):
            os.makedirs(f"{u.LIB}/{comp}/old")
            os.symlink("old", f"{u.LIB}/{comp}/current")
        u.sprig_plan = lambda c, state: ("sprig: nothing new", None, None)
        u.adapter_plan = lambda c, state: ("codex-acp: nothing new", None)
        self.pair = []  # results pair_smoke gives, in order; True when empty
        u.pair_smoke = self.pair_smoke
        self.sent = []
        u.notify = lambda subject, body: self.sent.append((subject, body))
        self.continued = []
        u.continue_after_kit = lambda args, state, lock: self.continued.append(list(args))
        self.restarts = []  # (IDLE_WAIT_MINUTES, the units asked for: None = the active ones)
        self.active = ["buzz-agent@x.service", "buzz-agent@y.service"]
        u.restart_agents = self.restart_agents
        u.agents = lambda: list(self.active)
        self.unhealthy = []  # results agents_healthy gives, in order (False raises); True when empty
        u.agents_healthy = self.agents_healthy
        self.argv = sys.argv
        sys.argv = ["buzz-host-update"]

    def tearDown(self):
        sys.argv = self.argv
        shutil.rmtree(self.root)
        os.umask(self.umask)

    # --- helpers ---

    def write(self, path, text):
        full = os.path.join(self.work, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(text)

    def commit(self, path, text, message="change"):
        self.write(path, text)
        git(self.work, "add", "-A")
        git(self.work, "commit", "--quiet", "-m", message)
        git(self.work, "push", "--quiet", "origin", "HEAD:main")
        return self.head()

    def head(self):
        return git(self.work, "rev-parse", "HEAD")

    def stamp(self, commit, ack=()):
        with open(self.u.KIT_STAMP, "w") as f:
            json.dump({"commit": commit, "source": "/somewhere", "manual_ack": list(ack)}, f)

    def installed(self):
        with open(self.u.KIT_STAMP) as f:
            return json.load(f)["commit"]

    def payload(self):
        with open(self.u.UPDATER.rsplit("/", 1)[0] + "/payload") as f:
            return f.read()

    def state(self):
        with open(self.u.STATE) as f:
            return json.load(f)

    def pair_smoke(self):
        ok = self.pair.pop(0) if self.pair else True
        if not ok:
            raise self.u.PairError("buzz-acp could not initialize codex-acp: -32602")
        return True

    def restart_agents(self, c, units=None):
        self.restarts.append((c["IDLE_WAIT_MINUTES"], units))
        done = list(self.active if units is None else units)
        self.active = ["buzz-agent@y.service"]  # x failed on the new kit: no longer active
        return done

    def agents_healthy(self, units):
        if self.unhealthy and not self.unhealthy.pop(0):
            raise RuntimeError("not running steadily after the switch: buzz-agent@x.service")

    def subjects(self):
        return [s for s, _ in self.sent]

    # --- A1: what the contract asks for ---

    def test_up_to_date_does_nothing(self):
        self.assertEqual(self.u.main(), 0)
        self.assertEqual(self.installed(), self.first)
        self.assertEqual((self.sent, self.continued), ([], []))

    def test_a_new_commit_is_installed_quietly_and_the_run_continues_in_it(self):
        new = self.commit("buzz-genius/host/payload", "v2\n")
        self.assertEqual(self.u.main(), 0)
        self.assertEqual(self.installed(), new)
        self.assertEqual(self.payload(), "v2\n")  # the new kit's installer ran
        self.assertEqual(self.state()["kit_commit"], new)
        self.assertEqual(git(self.u.KIT_SRC, "rev-parse", "HEAD"), new)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.continued, [[]])  # the same (empty) arguments, in the new updater
        self.assertEqual(self.restarts, [])  # nothing the agents run changed

    def test_after_kit_does_not_run_the_kit_again(self):
        self.commit("buzz-genius/references/x.md", "doc\n")
        sys.argv = ["buzz-host-update", "--after-kit"]
        self.assertEqual(self.u.main(), 0)
        self.assertEqual(self.installed(), self.first)
        self.assertEqual(self.continued, [])

    def test_a_failing_install_is_rolled_back_once_and_not_retried(self):
        u = self.u
        new = self.commit("buzz-genius/host/payload", "v2 BREAK-INSTALL\n")
        self.assertEqual(u.main(), 0)  # rolled back and reported: handled
        self.assertEqual(self.installed(), self.first)
        self.assertEqual(self.payload(), "v1\n")  # the half-done install undone
        self.assertEqual(git(u.KIT_SRC, "rev-parse", "HEAD"), self.first)
        self.assertEqual(self.state()["refused"], {"kit": new})
        self.assertEqual(len(self.sent), 1, self.sent)
        self.assertIn(f"kit {new[:7]} failed its checks, rolled back to {self.first[:7]}", self.sent[0][0])
        self.assertIn("missing prerequisite: something", self.sent[0][1])
        self.assertEqual(self.continued, [])
        self.assertEqual(u.main(), 0)  # the next day: the same commit is not tried again
        self.assertEqual((self.installed(), len(self.sent)), (self.first, 1))
        newer = self.commit("buzz-genius/host/payload", "v3\n")
        self.assertEqual(u.main(), 0)  # main moved: tried, and it works
        self.assertEqual((self.installed(), self.payload()), (newer, "v3\n"))

    def test_a_kit_failing_its_check_is_rolled_back(self):
        new = self.commit("buzz-genius/host/payload", "v2 BREAK-CHECK\n")
        self.assertEqual(self.u.main(), 0)
        self.assertEqual((self.installed(), self.payload()), (self.first, "v1\n"))
        self.assertEqual(self.state()["refused"], {"kit": new})
        self.assertEqual(len(self.sent), 1)
        self.assertIn("--check is not clean", self.sent[0][1])

    def test_retry_tries_a_refused_commit_again(self):
        u = self.u
        new = self.commit("buzz-genius/host/payload", "v2\n")
        u.FAIL = "kit"
        u.main()
        u.FAIL = ""
        sys.argv = ["buzz-host-update", "--retry"]
        self.assertEqual(u.main(), 0)
        self.assertEqual(self.installed(), new)

    def test_a_commit_that_needs_a_host_side_step_is_announced_once_and_not_installed(self):
        u = self.u
        new = self.commit("buzz-genius/host/manual-steps",
                          "# steps\n2027-01-foo: add FOO=1 to /etc/buzz-agents/host.conf\n")
        for _ in range(3):
            self.assertEqual(u.main(), 0)
        self.assertEqual(self.installed(), self.first)
        self.assertEqual(len(self.sent), 1, self.sent)
        subject, body = self.sent[0]
        self.assertIn(f"kit {new[:7]} needs a host-side step", subject)
        self.assertIn("2027-01-foo: add FOO=1", body)
        self.assertIn(f"sudo {u.KIT_SRC}/buzz-genius/host/buzz-host-install", body)
        self.assertIn(f"checkout --quiet --detach {new}", body)

    def test_an_acknowledged_step_lets_later_commits_install(self):
        self.commit("buzz-genius/host/manual-steps", "2027-01-foo: add FOO=1\n")
        new = self.commit("buzz-genius/references/x.md", "doc\n")
        self.stamp(self.first, ack=["2027-01-foo"])  # the owner did it and installed by hand
        self.assertEqual(self.u.main(), 0)
        self.assertEqual(self.installed(), new)
        self.assertEqual(self.sent, [])

    def test_a_missing_source_is_refused_once(self):
        u = self.u
        shutil.rmtree(u.KIT_SRC)
        self.commit("buzz-genius/references/x.md", "doc\n")
        for _ in range(3):
            self.assertEqual(u.main(), 1)
        self.assertEqual(self.subjects(), [f"Buzz on {NODE}: kit updates stopped: the kit source is not safe to install from"])
        self.assertIn("is missing", self.sent[0][1])
        self.assertEqual(self.state()["failures"], 0)  # said once already; not also the generic alert
        self.assertEqual(self.installed(), self.first)

    def test_a_dirty_source_is_refused(self):
        with open(self.u.KIT_SRC + "/planted.sh", "w") as f:
            f.write("echo root\n")
        self.commit("buzz-genius/references/x.md", "doc\n")
        self.assertEqual(self.u.main(), 1)
        self.assertIn("has local changes", self.sent[0][1])
        self.assertEqual(self.installed(), self.first)

    def test_an_edited_tracked_file_is_refused(self):
        with open(self.u.KIT_SRC + "/buzz-genius/host/buzz-host-update", "a") as f:
            f.write("# edited\n")
        self.assertEqual(self.u.main(), 1)
        self.assertIn("has local changes", self.sent[0][1])

    def test_a_source_not_owned_by_root_is_refused(self):
        from unittest import mock
        with mock.patch("os.geteuid", return_value=os.getuid() + 1):  # the clone's owner is now someone else
            self.assertEqual(self.u.main(), 1)
        self.assertIn("is not owned by root", self.sent[0][1])
        self.assertEqual(self.installed(), self.first)

    def test_a_source_writable_by_others_is_refused(self):
        os.chmod(self.u.KIT_SRC + "/buzz-genius/host", 0o777)
        self.assertEqual(self.u.main(), 1)
        self.assertIn("writable by others", self.sent[0][1])

    def test_a_source_fetching_from_elsewhere_is_refused(self):
        git(self.u.KIT_SRC, "remote", "set-url", "origin", "https://example.org/other.git")
        self.assertEqual(self.u.main(), 1)
        self.assertIn("fetches from https://example.org/other.git", self.sent[0][1])

    def test_a_source_not_on_skills_main_is_refused_once(self):
        """review round 3: a commit made in the clone itself is not a landed kit"""
        u = self.u
        with open(u.KIT_SRC + "/local.txt", "w") as f:
            f.write("not on main\n")
        git(u.KIT_SRC, "add", "-A")
        git(u.KIT_SRC, "commit", "--quiet", "-m", "local")
        local = git(u.KIT_SRC, "rev-parse", "HEAD")
        self.commit("buzz-genius/host/payload", "v2\n")
        for _ in range(3):
            self.assertEqual(u.main(), 1)
        self.assertEqual(len(self.sent), 1, self.sent)
        self.assertIn(f"is at {local[:7]}, which is not on skills main", self.sent[0][1])
        self.assertEqual((self.installed(), self.payload()), (self.first, "v1\n"))
        self.assertEqual(git(u.KIT_SRC, "rev-parse", "HEAD"), local)  # left for a person to look at

    def test_an_earlier_commit_of_main_is_fine(self):
        """after a rollback the clone sits on the earlier commit, which main contains"""
        u = self.u
        second = self.commit("buzz-genius/host/payload", "v2\n")
        self.assertEqual(u.main(), 0)
        git(u.KIT_SRC, "checkout", "--quiet", "--detach", self.first)
        self.stamp(self.first)
        third = self.commit("buzz-genius/host/payload", "v3\n")
        self.assertEqual(u.main(), 0)
        self.assertEqual((self.installed(), self.payload()), (third, "v3\n"))
        self.assertNotEqual(second, third)

    # --- verification ---

    def test_agents_are_restarted_and_checked_when_a_file_they_run_changes(self):
        new = self.commit("buzz-genius/host/buzz-agent-launch", "#!/bin/sh\n")
        self.assertEqual(self.u.main(), 0)
        self.assertEqual(self.installed(), new)
        self.assertEqual(self.restarts, [("60", ["buzz-agent@x.service", "buzz-agent@y.service"])])

    def test_agents_that_do_not_stay_up_are_put_back(self):
        self.commit("buzz-genius/host/codex-fenced", "#!/bin/sh\n")
        self.unhealthy = [False, True]  # failing on the new kit, recovered on the old one
        self.assertEqual(self.u.main(), 0)
        self.assertEqual(self.installed(), self.first)
        self.assertEqual(git(self.u.KIT_SRC, "rev-parse", "HEAD"), self.first)
        # onto the new kit, then straight back: the same two units, the failed one included (review round 2)
        both = ["buzz-agent@x.service", "buzz-agent@y.service"]
        self.assertEqual(self.restarts, [("60", both), ("0", both)])
        self.assertEqual(len(self.sent), 1)
        self.assertIn("not running steadily", self.sent[0][1])

    def test_a_restart_that_dies_halfway_is_undone_in_full(self):
        """review round 4: the units are taken before the restart, not from its result"""
        self.commit("buzz-genius/host/buzz-agent-launch", "#!/bin/sh\n")
        calls = []

        def restart(c, units=None):
            calls.append((c["IDLE_WAIT_MINUTES"], units))
            if len(calls) == 1:
                raise subprocess.TimeoutExpired("systemctl restart buzz-agent@y.service", 180)
            return list(units)
        self.u.restart_agents = restart
        self.assertEqual(self.u.main(), 0)
        self.assertEqual(self.installed(), self.first)
        both = ["buzz-agent@x.service", "buzz-agent@y.service"]
        self.assertEqual(calls, [("60", both), ("0", both)])
        self.assertEqual(len(self.sent), 1)
        self.assertIn("timed out", self.sent[0][1])

    def test_agents_that_do_not_recover_on_the_old_kit_fail_the_run(self):
        self.commit("buzz-genius/host/codex-fenced", "#!/bin/sh\n")
        self.unhealthy = [False, False]
        self.assertEqual(self.u.main(), 1)
        self.assertEqual(self.installed(), self.first)  # the old kit is installed again all the same
        self.assertEqual(len(self.sent), 1)
        self.assertIn("putting", self.sent[0][0])
        self.assertIn("back failed too", self.sent[0][0])

    def test_a_kit_that_breaks_a_working_pair_is_rolled_back_with_one_alert(self):
        new = self.commit("buzz-genius/host/payload", "v2\n")
        self.pair[:] = [True, False]  # works before the install, not after
        self.assertEqual(self.u.main(), 0)  # the old kit is back and the pair works again
        self.assertEqual(self.installed(), self.first)
        self.assertEqual(len(self.sent), 1, self.sent)
        self.assertIn("upgrade rolled back", self.sent[0][0])
        self.assertIn(f"kit {new[:7]} was installed", self.sent[0][1])
        self.assertIn("The pair in place now works", self.sent[0][1])

    def test_a_kit_may_fix_a_pair_that_was_already_failing(self):
        new = self.commit("buzz-genius/host/buzz-codex-acp", "#!/bin/sh\n")
        self.pair[:] = [False]  # failing before the install; the new kit is the fix
        self.assertEqual(self.u.main(), 0)
        self.assertEqual(self.installed(), new)
        self.assertEqual(self.state()["pair"], "ok")

    def test_no_earlier_kit_on_record_fails_the_run(self):
        u = self.u
        os.unlink(u.KIT_STAMP)
        self.commit("buzz-genius/host/payload", "v2 BREAK-CHECK\n")
        self.assertEqual(u.main(), 1)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("no earlier kit on record", self.sent[0][0])

    def test_a_kit_from_a_commit_main_lacks_cannot_be_put_back(self):
        u = self.u
        self.stamp("0" * 40)  # installed by hand from an unlanded branch
        self.commit("buzz-genius/host/payload", "v2 BREAK-CHECK\n")
        self.assertEqual(u.main(), 1)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("the kit it replaced, 0000000, is not in", self.sent[0][0])

    def test_a_dry_run_fetches_nothing_and_changes_nothing(self):
        u = self.u
        before = git(u.KIT_SRC, "rev-parse", "refs/remotes/origin/main")
        self.commit("buzz-genius/references/x.md", "doc\n")
        sys.argv = ["buzz-host-update", "--dry-run"]
        self.assertEqual(u.main(), 0)
        self.assertEqual(git(u.KIT_SRC, "rev-parse", "refs/remotes/origin/main"), before)
        self.assertEqual(self.installed(), self.first)
        self.assertEqual((self.sent, self.continued), ([], []))

    def test_only_kit_runs_the_kit_alone(self):
        u = self.u
        new = self.commit("buzz-genius/references/x.md", "doc\n")
        u.sprig_plan = lambda c, state: self.fail("--only kit must not plan sprig")
        u.adapter_plan = lambda c, state: self.fail("--only kit must not plan the adapter")
        sys.argv = ["buzz-host-update", "--only", "kit"]
        self.assertEqual(u.main(), 0)
        self.assertEqual(self.installed(), new)


if __name__ == "__main__":
    unittest.main()
