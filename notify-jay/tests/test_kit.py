#!/usr/bin/env python3
"""notify-jay-kit against a made-up host: a temporary root directory, a local
repository in place of GitHub, systemctl calls only written down. No root, no
network.

  python3 -B tests/test_kit.py [--parallel]
"""
import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

if 0 in (os.getuid(), os.geteuid()):
    # As root the kit ignores the test directory and would change this host.
    sys.exit("run these tests as an ordinary user, not as root")

SKILL = Path(__file__).resolve().parents[1]
NOTIFIER, KIT = "usr/local/bin/notify-jay", "usr/local/sbin/notify-jay-kit"
TIMER = "etc/systemd/system/notify-jay-flush.timer"
PASS = "print('ran')\n"


class Kit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="notify-jay-kit-test.")
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.root, self.origin = self.dir / "root", self.dir / "origin"
        self.data = self.root / "var/lib/notify-jay-kit"
        self.origin.mkdir()
        (self.root / "run").mkdir(parents=True)
        self.git("init", "-q", "-b", "main")
        shutil.copytree(SKILL / "host", self.origin / "notify-jay/host")
        for name in ("test_notify_jay.py", "test_kit.py"):
            self.put(f"tests/{name}", PASS)
        self.first = self.commit("first")
        conf = self.root / "etc/notify-jay/notify-jay.conf"
        conf.parent.mkdir(parents=True)
        conf.write_text("MAIL_FROM=a@example.org\nMAIL_TO=b@example.org\n")
        self.sender = self.dir / "sender"
        self.sender.write_text('#!/bin/sh\n{ echo "$@"; cat; } >>"$LOG"\n')
        self.sender.chmod(0o755)
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.dir), "NOTIFY_JAY_KIT_ROOT": str(self.root),
                    "NOTIFY_JAY_KIT_URL": str(self.origin), "NOTIFY_JAY_CONF": str(conf),
                    "NOTIFY_JAY_STATE": str(self.dir / "state"), "NOTIFY_JAY_JOURNAL": "/nonexistent",
                    "NOTIFY_JAY_SENDER": str(self.sender), "LOG": str(self.dir / "notices")}

    # --- the repository

    def git(self, *args):
        env = {"PATH": os.environ["PATH"], "HOME": str(self.dir), "GIT_CONFIG_NOSYSTEM": "1"}
        for who in ("AUTHOR", "COMMITTER"):
            env[f"GIT_{who}_NAME"], env[f"GIT_{who}_EMAIL"] = "t", "t@example.org"
        return subprocess.run(["git", "-C", str(self.origin), *args], env=env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def put(self, name, text):
        path = self.origin / "notify-jay" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def change(self, name, text):
        """A new version in which one installed file is different."""
        self.put(f"host/root/{name}", text)
        return self.commit(f"change {name}")

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")

    # --- the host

    def kit(self, *args, first=False):
        path = SKILL / "host/root" / KIT if first else self.root / KIT
        done = subprocess.run([str(path), *args], env=self.env, capture_output=True, text=True, timeout=120)
        self.out = done.stdout + done.stderr
        return done.returncode

    def broken_kit(self, change):
        """The kit's command with some Python run before its main()."""
        script = self.dir / "broken-kit"
        script.write_text(f'''#!/usr/bin/python3 -I
code = open({str(SKILL / 'host/root' / KIT)!r}).read().split('if __name__ == "__main__":')
exec(compile(code[0], "kit", "exec"))
{change}
exec("if True:" + code[1])
''')
        return script

    def dies_at_each_step(self, *command):
        """Yields after each run of the command that was killed at its first,
        second, ... write or systemctl call, on a fresh copy of the host."""
        script = self.broken_kit("""
left = int(os.environ["DIE"])
def counted(function):
    def call(*args, **kw):
        global left
        left -= 1
        if left == 0:
            os._exit(9)
        return function(*args, **kw)
    return call
write, systemctl = counted(write), counted(systemctl)
""")
        saved = self.dir / "saved"
        shutil.copytree(self.root, saved)
        for n in range(1, 200):
            shutil.rmtree(self.root)
            shutil.copytree(saved, self.root)
            done = subprocess.run([sys.executable, str(script), *command], env={**self.env, "DIE": str(n)},
                                  capture_output=True, text=True, timeout=60)
            if done.returncode != 9:
                break
            yield n
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertGreater(n, 5)

    def ok(self, *args, **kw):
        self.assertEqual(self.kit(*args, **kw), 0, self.out)

    def install(self, *args):
        # As the guide says: the command is put in place first, by hand.
        path = self.root / KIT
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(SKILL / "host/root" / KIT, path)
        self.ok("install", *args)

    def read(self, name=NOTIFIER):
        return (self.root / name).read_text()

    def state(self, **changes):
        path = self.data / "state.json"
        state = {**json.loads(path.read_text()), **changes}
        path.write_text(json.dumps(state))
        return state

    def calls(self):
        path = self.root / "systemctl.log"
        text = path.read_text() if path.exists() else ""
        path.unlink(missing_ok=True)
        return text

    def notices(self):
        path = self.dir / "notices"
        text = path.read_text() if path.exists() else ""
        path.unlink(missing_ok=True)
        return text

    def host_files(self):
        """Everything that is not the kit's own data or the test's."""
        return {str(p.relative_to(self.root)): (p.read_bytes(), p.stat().st_mode)
                for top in ("usr", "etc") for p in (self.root / top).rglob("*")
                if p.is_file() and p.name != "notify-jay-kit"}


class Install(Kit):
    def test_install_and_check(self):
        self.install()
        calls = self.calls()
        for line in ("enable --now notify-jay-flush.timer", "enable --now notify-jay-update.timer",
                     "--global enable notify-jay-flush.timer", "start --no-block notify-jay-flush.service"):
            self.assertIn(line + "\n", calls)
        self.ok("check")
        self.assertEqual(self.state()["commit"], self.first)
        self.assertEqual((self.root / NOTIFIER).stat().st_mode & 0o777, 0o755)
        self.assertEqual((self.root / TIMER).stat().st_mode & 0o777, 0o644)
        self.assertEqual(self.notices(), "")
        self.assertNotEqual(self.kit("install"), 0)
        (self.root / NOTIFIER).write_text("#!/bin/sh\n")
        self.assertEqual(self.kit("check"), 1)
        self.assertIn("is not the kit's", self.out)
        self.assertNotEqual(self.kit("update"), 0)              # nor is it overwritten unasked
        (self.root / NOTIFIER).write_text(f"#!/bin/sh\ntouch {self.dir}/ran\n")
        self.assertEqual(self.kit("check"), 1)                  # nor run
        self.assertFalse((self.dir / "ran").exists())

    def test_check_sees_unusable_settings(self):
        self.install()
        conf = self.root / "etc/notify-jay/notify-jay.conf"
        conf.write_text("# nothing\n")
        self.assertEqual(self.kit("check"), 1)
        self.assertIn("finds a problem", self.out)

    def test_remove_cut_off_can_be_run_again(self):
        old = self.root / NOTIFIER
        old.parent.mkdir(parents=True)
        old.write_text("#!/bin/sh\n# old\n")
        old.chmod(0o755)
        before = self.host_files()
        self.install()
        for _ in self.dies_at_each_step("remove"):
            self.ok("remove")
            self.assertEqual(self.host_files(), before)

    def test_first_install_cut_off(self):
        before = self.host_files()
        self.install()
        after = self.host_files()
        self.ok("remove")
        path = self.root / KIT
        shutil.copy(SKILL / "host/root" / KIT, path)
        for _ in self.dies_at_each_step("install"):
            if self.kit("install"):
                self.assertIn("installed already", self.out)
            self.assertEqual(self.host_files(), after)
            self.ok("remove")
            self.assertEqual(self.host_files(), before)
            self.assertFalse(path.exists())

    def test_remove_puts_back_what_was_there(self):
        for name, text, mode in ((NOTIFIER, "#!/bin/bash\n# the old one\n", 0o755), (TIMER, "old timer\n", 0o644)):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
            path.chmod(mode)
        before = self.host_files()
        self.install()
        self.assertNotEqual(self.host_files(), before)
        self.change(NOTIFIER, self.read() + "# newer\n")
        self.ok("update")                                       # what was there first stays remembered
        self.calls()
        self.ok("remove")
        self.assertEqual(self.host_files(), before)
        self.assertFalse(self.data.exists())
        calls = self.calls()
        self.assertIn("disable --now notify-jay-update.timer", calls)
        self.assertLess(calls.index("--global disable"), calls.index("\ndaemon-reload"))
        self.assertNotIn("disable --now notify-jay-flush.timer", calls)     # the old copy had it

    def test_remove_on_a_host_that_had_none_and_leaves_strangers_alone(self):
        before = self.host_files()
        self.install()
        self.ok("remove")
        self.assertEqual(self.host_files(), before)
        self.assertIn("report to nobody", self.out)
        self.install()
        (self.root / NOTIFIER).unlink()
        (self.root / NOTIFIER).symlink_to("/bin/true")
        self.ok("remove")
        self.assertTrue((self.root / NOTIFIER).is_symlink())
        self.assertIn("left alone", self.out)

    def test_a_first_install_that_fails_changes_nothing(self):
        old = self.root / NOTIFIER
        old.parent.mkdir(parents=True)
        old.write_text("#!/bin/sh\necho the old one\n")
        old.chmod(0o755)
        before = self.host_files()
        self.change(NOTIFIER, "#!/usr/bin/python3\nraise SystemExit(3)\n")
        self.assertNotEqual(self.kit("install", first=True), 0)
        self.assertEqual(self.host_files(), before)
        self.git("revert", "--no-edit", "HEAD")
        self.install()

    def test_updates_off_stays_off(self):
        self.install("--updates-off")
        self.assertIn("disable --now notify-jay-update.timer", self.calls())
        self.change(NOTIFIER, self.read() + "# newer\n")
        self.ok("update")                                       # by hand it still works
        self.assertNotIn("enable --now notify-jay-update.timer", self.calls().replace("disable", ""))
        self.ok("updates", "on")
        self.assertIn("enable --now notify-jay-update.timer", self.calls())

    def test_only_a_directory_of_its_own(self):
        self.data.mkdir(parents=True)
        self.data.chmod(0o777)
        self.assertNotEqual(self.kit("install", first=True), 0)
        self.assertIn("only root can write", self.out)

    def test_links_in_a_version_are_refused(self):
        (self.origin / "notify-jay/references").mkdir()
        (self.origin / "notify-jay/references/evil").symlink_to("/etc/shadow")
        self.commit("a link")
        self.assertNotEqual(self.kit("install", first=True), 0)
        self.assertIn("not a plain file", self.out)
        self.assertFalse((self.root / NOTIFIER).exists())

    def test_one_at_a_time(self):
        self.install()
        with open(self.root / "run/notify-jay-kit.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            for command in ("update", "remove", "rollback"):
                self.assertNotEqual(self.kit(command), 0)
                self.assertIn("another notify-jay-kit", self.out)
            self.ok("check")


class Update(Kit):
    def setUp(self):
        super().setUp()
        self.install()
        self.old = self.read()

    def test_update_and_rollback(self):
        (self.origin / "another-skill").write_text("x")
        self.commit("not about the kit")
        self.ok("update")
        self.assertIn("is the newest", self.out)
        new = self.change(NOTIFIER, self.old + "# newer\n")
        self.ok("update")
        self.assertTrue(self.read().endswith("# newer\n"))
        self.assertEqual(self.state()["commit"], new)
        self.ok("check")
        self.assertEqual(self.notices(), "")                    # good news is no news
        self.ok("rollback")
        self.assertEqual((self.read(), self.state()["commit"]), (self.old, self.first))
        self.ok("update")                                       # and it stays rolled back
        self.assertEqual(self.read(), self.old)
        self.ok("check")                                        # on purpose, so not a problem
        self.assertIn("was rolled back", self.out)
        self.assertNotEqual(self.kit("rollback"), 0)
        self.ok("update", "--retry")
        self.assertTrue(self.read().endswith("# newer\n"))
        self.ok("check")

    def test_a_bad_version_is_undone_and_told_once(self):
        before = self.host_files()
        for name, text, reason in (
                ("tests/test_notify_jay.py", "import sys\nsys.exit('one test failed')\n", "one test failed"),
                (f"host/root/{NOTIFIER}", "def broken(:\n", "does not parse"),
                ("host/root/usr/local/bin/other", "a file of the host's\n", "other files than this"),
                (f"host/root/{NOTIFIER}", "#!/usr/bin/python3\nraise SystemExit(3)\n", "does not pass"),
                (f"host/root/{NOTIFIER}", self.old.replace('return 1 if problems else 0', 'return 1'),
                 "does not pass")):
            for path, text_ in (("tests/test_notify_jay.py", PASS), (f"host/root/{NOTIFIER}", self.old), (name, text)):
                self.put(path, text_)
            self.commit("bad")
            self.ok("update")
            self.assertEqual(self.host_files(), before)
            (self.origin / "another-skill").write_text(reason + name)
            self.commit("unrelated")                            # the same bad kit in a new commit
            self.ok("update")
            notices = self.notices()
            self.assertEqual(notices.count("notify-jay could not be updated"), 1, notices)
            self.assertIn(reason, notices)
            self.assertEqual(self.kit("check"), 1)              # drift checks see it too
            self.assertIn("was undone", self.out)
            (self.origin / "notify-jay/host/root/usr/local/bin/other").unlink(missing_ok=True)
        self.put(f"host/root/{NOTIFIER}", self.old)
        self.commit("back to what is installed here")
        self.ok("update")
        self.ok("check")                                        # and nothing is held against it
        self.change(NOTIFIER, self.old + "# repaired\n")
        self.ok("update")
        self.assertTrue(self.read().endswith("# repaired\n"))
        self.ok("check")

    def test_cut_off_at_any_moment(self):
        """The next run must end with the new version whole, or the old one."""
        before = self.host_files()
        self.change(NOTIFIER, self.old + "# newer\n")
        self.change(TIMER, self.read(TIMER) + "# newer\n")
        for _ in self.dies_at_each_step("update"):
            self.assertTrue(self.read().startswith("#!"))       # never half a file
            self.origin.rename(self.dir / "away")               # offline: all it can do is repair
            self.ok("update")
            (self.dir / "away").rename(self.origin)
            if self.read() == self.old:
                self.assertEqual(self.host_files(), before)
            self.ok("check")
            self.ok("update")
            self.assertTrue(self.read().endswith("# newer\n"))
            self.ok("check")

    def test_main_goes_back_to_the_version_rollback_needs(self):
        first = self.state()["current"]
        self.change(NOTIFIER, self.old + "# newer\n")
        self.ok("update")
        self.put(f"host/root/{NOTIFIER}", self.old)
        (self.origin / "notify-jay/references").mkdir()
        (self.origin / "notify-jay/references/link").symlink_to("/etc/shadow")
        self.commit("the first version again, but it cannot be unpacked")
        self.ok("update")
        self.assertIn("could not be updated", self.notices())
        self.assertTrue(self.read().endswith("# newer\n"))
        self.ok("rollback")
        self.assertEqual((self.read(), self.state()["current"]), (self.old, first))
        self.ok("update", "--retry")                            # it is the installed one now
        (self.origin / "notify-jay/references/link").unlink()
        self.change(NOTIFIER, self.old + "# newer\n")
        self.ok("update", "--retry")
        self.change(NOTIFIER, self.old)
        self.ok("update", "--retry")                            # and the same without the failure
        self.assertEqual(self.read(), self.old)
        self.ok("check")
        self.ok("rollback")
        self.assertTrue(self.read().endswith("# newer\n"))

    def test_a_damaged_copy_is_seen_and_never_restored_from(self):
        before = self.host_files()
        copy = self.data / "releases" / self.state()["current"]
        self.change(NOTIFIER, self.old + "# newer\n")
        whole = self.dir / "whole"
        shutil.copytree(self.root, whole)
        for harm in (lambda: (copy / "host/root" / TIMER).unlink(),
                     lambda: (copy / "host/root" / NOTIFIER).write_text("half"),
                     lambda: (copy / "files.json").unlink(),
                     lambda: (copy / "files.json").write_text("{}"),
                     lambda: self.unlist(copy, TIMER),
                     lambda: self.unlist(copy, NOTIFIER),
                     lambda: self.lose_the_notifier(copy),
                     lambda: shutil.rmtree(copy)):
            harm()
            self.assertEqual(self.kit("check"), 1)
            self.assertIn("is damaged", self.out)
            self.assertNotEqual(self.kit("update"), 0)
            self.state(pending="cut-off")
            self.assertNotEqual(self.kit("update"), 0)          # nothing to restore from: hands off
            self.assertEqual(self.host_files(), before)
            shutil.rmtree(self.root)
            shutil.copytree(whole, self.root)
        for harm in (lambda: (copy / "host/root" / TIMER).unlink(),
                     lambda: (copy / "files.json").unlink(),
                     lambda: self.unlist(copy, TIMER)):
            harm()
            self.ok("remove")                                   # the way to repair it
            self.assertFalse((self.root / TIMER).exists())
            self.assertNotIn("left alone", self.out)
            self.install()
            self.ok("check")
            copy = self.data / "releases" / self.state()["current"]

    def lose_the_notifier(self, copy):
        self.unlist(copy, NOTIFIER)
        (copy / "host/root" / NOTIFIER).unlink()

    def unlist(self, copy, name):
        path = copy / "files.json"
        files = json.loads(path.read_text())
        del files[name]
        path.write_text(json.dumps(files))

    def test_check_sees_that_rollback_would_fail(self):
        first = self.state()["current"]
        self.change(NOTIFIER, self.old + "# newer\n")
        self.ok("update")
        (self.data / "releases" / first / "host/root" / TIMER).unlink()
        self.assertEqual(self.kit("check"), 1)
        self.assertIn("nothing to go back to", self.out)
        before = self.host_files()
        self.assertNotEqual(self.kit("rollback"), 0)
        self.assertEqual(self.host_files(), before)
        self.ok("update")

    def test_when_the_old_version_cannot_be_put_back_either(self):
        self.change(NOTIFIER, self.old + "# newer\n")
        script = self.broken_kit("""
def systemctl(*args):
    if "enable" in args:
        raise Failed("systemd is not having it")
""")
        done = subprocess.run([sys.executable, str(script), "update"], env=self.env, capture_output=True, text=True)
        self.assertEqual(done.returncode, 1)
        self.assertIn("half updated", self.notices())
        self.assertIsNotNone(self.state()["pending"])
        self.assertIsNone(self.state().get("rejected"))
        self.ok("update")                                       # restores, then tries again
        self.assertTrue(self.read().endswith("# newer\n"))
        self.ok("check")

    def test_the_command_itself_only_by_hand(self):
        old = self.read(KIT)
        self.change(KIT, old + "# newer\n")
        self.ok("update")
        self.assertIn("self-update", self.out)
        self.assertEqual(self.read(KIT), old)
        self.put("tests/test_kit.py", "raise SystemExit('no')\n")
        self.commit("its tests fail")
        self.assertNotEqual(self.kit("self-update"), 0)
        self.assertEqual(self.read(KIT), old)
        self.put("tests/test_kit.py", PASS)
        self.commit("they pass")
        self.ok("self-update")
        self.assertTrue(self.read(KIT).endswith("# newer\n"))
        self.ok("check")

    def test_no_network_is_no_failure_until_it_lasts(self):
        self.origin.rename(self.dir / "gone")
        self.ok("update")
        self.assertIn("trying again next time", self.out)
        self.state(installed=0)
        self.assertNotEqual(self.kit("update"), 0)
        self.assertIn("no contact", self.out)

    def test_a_rewritten_main_stops_updates(self):
        self.git("checkout", "-q", "--orphan", "other")
        self.change(NOTIFIER, self.old + "# from elsewhere\n")
        self.git("branch", "-M", "main")
        self.assertNotEqual(self.kit("update"), 0)
        self.assertIn("no longer contains", self.out)
        self.assertEqual(self.read(), self.old)

    def test_a_broken_notifier_does_not_silence_the_kit(self):
        """tell() falls back on the copies it keeps."""
        self.change(NOTIFIER, "def broken(:\n")
        script = self.broken_kit("""
told = tell
def tell(*args):
    (ROOT / NOTIFIER).write_text("junk")
    told(*args)
""")
        subprocess.run([sys.executable, str(script), "update"], env=self.env, check=True, capture_output=True)
        self.assertIn("could not be updated", self.notices())


def parallel():
    from concurrent.futures import ThreadPoolExecutor
    names = [f"{type(test).__name__}.{test._testMethodName}" for group in
             unittest.defaultTestLoader.loadTestsFromModule(sys.modules["__main__"]) for test in group]
    with ThreadPoolExecutor(8) as pool:
        done = list(pool.map(lambda name: subprocess.run([sys.executable, "-B", __file__, name],
                                                         capture_output=True, text=True), names))
    print("".join(d.stderr for d in done if d.returncode))
    print(f"{sum(not d.returncode for d in done)} of {len(names)} tests passed")
    return any(d.returncode for d in done) or not names


if __name__ == "__main__":
    sys.exit(parallel()) if sys.argv[1:] == ["--parallel"] else unittest.main()
