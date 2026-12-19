"""Hermetic tests for host/buzz-codex-acp and buzz-host-update's pair check.

A temporary tree stands in for /usr/local: a fake adapter that echoes what
it reads, and fake buzz-acp scripts. No network, no root, no live services.
Run from the skill: python3 -B -m unittest discover -s tests
"""
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HOST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "host")

# Echoes every stdin line to stdout; `--exit N` exits N at once instead.
FAKE_ADAPTER = """#!/usr/bin/env python3
import sys
if sys.argv[1:2] == ["--exit"]:
    print("bye", flush=True)
    sys.exit(int(sys.argv[2]))
for line in sys.stdin:
    sys.stdout.write(line)
    sys.stdout.flush()
"""

SPRIG_INIT = {"jsonrpc": "2.0", "id": 0, "method": "initialize",
              "params": {"protocolVersion": 2, "clientCapabilities": {"terminal": False},
                         "clientInfo": {"name": "buzz-acp", "version": "0.1.0"}}}


def tree(root):
    """root/usr/local/{libexec/buzz-codex-acp, lib/buzz/codex-acp/current/...} -> wrapper path."""
    local = os.path.join(root, "usr/local")
    bin_dir = os.path.join(local, "lib/buzz/codex-acp/1.0.0/node_modules/.bin")
    os.makedirs(bin_dir)
    os.symlink("1.0.0", os.path.join(local, "lib/buzz/codex-acp/current"))
    with open(os.path.join(bin_dir, "codex-acp"), "w") as f:
        f.write(FAKE_ADAPTER.replace("/usr/bin/env python3", sys.executable))
    os.chmod(os.path.join(bin_dir, "codex-acp"), 0o755)
    os.makedirs(os.path.join(local, "libexec"))
    wrapper = os.path.join(local, "libexec/buzz-codex-acp")
    shutil.copy2(os.path.join(HOST, "buzz-codex-acp"), wrapper)
    return wrapper


class Wrapper(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.wrapper = tree(self.root)

    def tearDown(self):
        shutil.rmtree(self.root)

    def through(self, data, args=()):
        r = subprocess.run([sys.executable, self.wrapper, *args], input=data,
                           capture_output=True, timeout=30)
        return r.returncode, r.stdout

    def test_sprig_initialize_goes_on_as_version_1(self):
        rc, out = self.through(json.dumps(SPRIG_INIT).encode() + b"\n")
        self.assertEqual(rc, 0)
        sent = json.loads(out)
        self.assertEqual(sent["params"]["protocolVersion"], 1)
        self.assertEqual(sent["params"]["clientInfo"], SPRIG_INIT["params"]["clientInfo"])
        self.assertEqual(sent["params"]["clientCapabilities"], SPRIG_INIT["params"]["clientCapabilities"])
        self.assertEqual(sent["id"], 0)

    def test_well_formed_version_2_is_untouched(self):
        line = b'{"jsonrpc":"2.0","id":0,"method":"initialize","params":{"protocolVersion":2,' \
               b'"info":{"name":"x","version":"1"},"capabilities":{}}}\n'
        self.assertEqual(self.through(line), (0, line))

    def test_version_1_and_other_traffic_byte_for_byte(self):
        v1 = dict(SPRIG_INIT, params=dict(SPRIG_INIT["params"], protocolVersion=1))
        data = (b'{"jsonrpc":"2.0","method":"note","params":{"text":"initialize"}}\n'
                + json.dumps(v1).encode() + b"\n"
                + b'{"jsonrpc":"2.0","id":1,"method":"session/new","params":{"protocolVersion":2}}\n'
                + b"not json\n" + b"tail without newline")
        self.assertEqual(self.through(data), (0, data))

    def test_only_the_first_initialize_is_repaired_and_the_rest_streams(self):
        big = b'{"jsonrpc":"2.0","id":1,"method":"session/prompt","params":{"x":"' + b"a" * 300000 + b'"}}\n'
        again = json.dumps(dict(SPRIG_INIT, id=7)).encode() + b"\n"
        rc, out = self.through(b"\n" + json.dumps(SPRIG_INIT).encode() + b"\n" + big + again)
        lines = out.split(b"\n")
        self.assertEqual(lines[0], b"")
        self.assertEqual(json.loads(lines[1])["params"]["protocolVersion"], 1)
        self.assertEqual(lines[2] + b"\n", big)
        self.assertEqual(lines[3] + b"\n", again)  # already repaired once: passed as is

    def test_arguments_and_exit_status_reach_the_adapter(self):
        self.assertEqual(self.through(b"", ("--exit", "3")), (3, b"bye\n"))

    def test_returns_and_leaves_nothing_while_stdin_stays_open(self):
        t = time.time()
        p = subprocess.Popen([sys.executable, self.wrapper, "--exit", "0"], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out, err = p.stdout.read(), p.stderr.read()  # EOF on both although stdin is open
        p.stdout.close()
        p.stderr.close()
        self.assertEqual((p.wait(timeout=10), out), (0, b"bye\n"))
        self.assertLess(time.time() - t, 10)
        deadline = time.time() + 5
        while time.time() < deadline and self.copiers():
            time.sleep(0.1)
        self.assertEqual(self.copiers(), [])
        p.stdin.close()

    def copiers(self):
        found = []
        for pid in filter(str.isdigit, os.listdir("/proc")):
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    if self.wrapper.encode() in f.read():
                        found.append(pid)
            except OSError:
                pass
        return found


def load_updater(root, path=os.path.join(HOST, "buzz-host-update")):
    os.environ["BUZZ_HOST_TEST_ROOT"] = root
    try:
        loader = importlib.machinery.SourceFileLoader("buzz_host_update", path)
        spec = importlib.util.spec_from_loader(loader.name, loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        return mod
    finally:
        del os.environ["BUZZ_HOST_TEST_ROOT"]


class Pair(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.u = load_updater(self.root)
        for comp in ("sprig", "codex-acp"):
            os.makedirs(f"{self.u.LIB}/{comp}/x")
            os.symlink("x", f"{self.u.LIB}/{comp}/current")
        os.makedirs(self.u.BIN)

    def tearDown(self):
        shutil.rmtree(self.root)

    def fake_buzz_acp(self, body):
        path = f"{self.u.BIN}/buzz-acp"
        with open(path, "w") as f:
            f.write("#!/bin/sh\n" + body + "\n")
        os.chmod(path, 0o755)

    def test_links_codex_acp_to_the_wrapper(self):
        self.u.link_bins()
        self.assertEqual(os.readlink(f"{self.u.BIN}/codex-acp"), self.u.SHIM)
        self.assertEqual(self.u.SHIM, self.root + "/usr/local/libexec/buzz-codex-acp")

    def test_pair_passes_on_a_method_list(self):
        self.fake_buzz_acp('[ "$1 $2 $3" = "auth-methods --agent-command ' + self.u.BIN
                           + '/codex-acp" ] && echo \'{"methods": []}\'')
        self.u.pair_smoke()

    def test_pair_keeps_the_updaters_path_and_a_throwaway_home(self):
        out = os.path.join(self.root, "env.txt")
        self.fake_buzz_acp(f'printf "%s\\n%s\\n" "$PATH" "$HOME" > {out}; echo \'{{"methods": []}}\'')
        path = os.environ.get("PATH")
        os.environ["PATH"] = "/opt/node/bin:/usr/bin:/bin"
        try:
            self.u.pair_smoke()
        finally:
            os.environ["PATH"] = path
        with open(out) as f:
            seen_path, seen_home = f.read().splitlines()
        self.assertEqual(seen_path, f"{self.u.BIN}:/opt/node/bin:/usr/bin:/bin")
        self.assertNotEqual(seen_home, os.environ.get("HOME"))
        self.assertFalse(os.path.exists(seen_home))  # removed afterwards

    def test_pair_fails_on_the_initialize_error(self):
        self.fake_buzz_acp('echo "Error: agent initialize failed: Agent reported error (code -32602): '
                           'Invalid params" >&2; exit 1')
        with self.assertRaisesRegex(RuntimeError, "-32602"):
            self.u.pair_smoke()

    def test_pair_fails_on_unexpected_output(self):
        self.fake_buzz_acp("echo hello")
        with self.assertRaises(RuntimeError):
            self.u.pair_smoke()

    def test_pair_not_checked_until_both_are_installed(self):
        os.unlink(f"{self.u.LIB}/codex-acp/current")
        self.fake_buzz_acp("exit 1")
        self.u.pair_smoke()



class TestTree(unittest.TestCase):
    """BUZZ_HOST_TEST_ROOT works from a checkout and from the installed layout (review round 3)."""

    def setUp(self):
        self.root = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.root)

    def test_from_the_checkout(self):
        u = load_updater(self.root + "/t")
        u.prepare_test_tree(copy_shim=True)
        with open(u.SHIM, "rb") as a, open(os.path.join(HOST, "buzz-codex-acp"), "rb") as b:
            self.assertEqual(a.read(), b.read())

    def test_from_the_installed_layout(self):
        sbin, libexec = self.root + "/sys/usr/local/sbin", self.root + "/sys/usr/local/libexec"
        os.makedirs(sbin)
        os.makedirs(libexec)
        shutil.copy2(os.path.join(HOST, "buzz-host-update"), sbin)
        with open(libexec + "/buzz-codex-acp", "w") as f:
            f.write("installed wrapper")
        u = load_updater(self.root + "/t", sbin + "/buzz-host-update")
        u.INSTALLED_SHIM = libexec + "/buzz-codex-acp"  # stands in for /usr/local/libexec
        u.prepare_test_tree(copy_shim=True)
        with open(u.SHIM) as f:
            self.assertEqual(f.read(), "installed wrapper")

    def test_a_dry_run_touches_no_wrapper(self):
        u = load_updater(self.root + "/t")
        u.INSTALLED_SHIM = self.root + "/nowhere"
        os.makedirs(os.path.dirname(u.SHIM))
        with open(u.SHIM, "w") as f:
            f.write("left alone")
        u.prepare_test_tree(copy_shim=False)
        with open(u.SHIM) as f:
            self.assertEqual(f.read(), "left alone")
        self.assertTrue(os.path.isdir(os.path.dirname(u.LOCK)))


class Alerts(unittest.TestCase):
    """One alert per pair failure, whichever path finds it (review F1)."""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.u = u = load_updater(self.root)
        for comp in ("sprig", "codex-acp"):
            os.makedirs(f"{u.LIB}/{comp}/old")
            os.symlink("old", f"{u.LIB}/{comp}/current")
        self.sent = []
        u.notify = lambda subject, body: self.sent.append((subject, body))
        u.sprig_plan = lambda c, state: ("sprig: nothing new", None, None)
        u.adapter_plan = lambda c, state: ("codex-acp: nothing new", None)
        u.kit_upgrade = lambda c, state: False  # the kit has its own tests (test_kit_self_install)
        u.FAIL = "pair"
        self.argv = sys.argv
        sys.argv = ["buzz-host-update"]

    def tearDown(self):
        sys.argv = self.argv
        shutil.rmtree(self.root)

    def state(self):
        with open(self.u.STATE) as f:
            return json.load(f)

    def test_a_failing_pair_alerts_once_and_not_as_a_generic_failure(self):
        for _ in range(4):
            self.assertEqual(self.u.main(), 1)
        self.assertEqual([s for s, _ in self.sent], ["Buzz on %s: geniuses cannot start their agent" % os.uname().nodename])
        self.assertEqual(self.state()["failures"], 0)
        self.u.FAIL = ""
        self.u.pair_smoke = lambda: True  # checked and working
        self.assertEqual(self.u.main(), 0)
        self.assertEqual(self.state()["pair"], "ok")

    def test_a_rollback_for_the_pair_is_the_only_alert(self):
        u = self.u
        u.adapter_plan = lambda c, state: ("codex-acp old -> new", "new")

        def install(version):
            os.makedirs(f"{u.LIB}/codex-acp/{version}")
            return version
        u.adapter_install = install
        u.adapter_smoke = lambda ident: None
        self.assertEqual(u.main(), 1)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("upgrade rolled back", self.sent[0][0])
        self.assertIn("codex-acp new was installed", self.sent[0][1])
        self.assertIn("rolled back to old", self.sent[0][1])
        self.assertIn("does not initialize either", self.sent[0][1])  # forced: the old pair fails too
        self.assertEqual(os.readlink(f"{u.LIB}/codex-acp/current"), "old")
        self.assertEqual(self.state()["refused"], {"codex-acp": "new"})
        self.assertEqual(self.state()["pair"], "failing")
        u.adapter_plan = lambda c, state: ("codex-acp new already failed here", None)  # as `refused` makes it
        self.assertEqual(u.main(), 1)  # the next day, still failing: no second alert
        self.assertEqual(len(self.sent), 1)

    def test_a_rollback_to_a_working_pair_says_nothing_more(self):
        u = self.u
        u.adapter_plan = lambda c, state: ("codex-acp old -> new", "new")

        def install(version):
            os.makedirs(f"{u.LIB}/codex-acp/{version}")
            return version
        u.adapter_install = install
        u.adapter_smoke = lambda ident: None
        u.FAIL = ""
        real = u.pair_smoke
        u.pair_smoke = lambda: (_ for _ in ()).throw(u.PairError("new pair broken")) \
            if os.readlink(f"{u.LIB}/codex-acp/current") == "new" else True
        self.assertEqual(u.main(), 0)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("The pair in place now works", self.sent[0][1])
        self.assertEqual(self.state()["pair"], "ok")
        u.pair_smoke = real

    def test_a_first_adapter_the_pair_rejects_fails_the_run(self):
        u = self.u
        os.unlink(f"{u.LIB}/codex-acp/current")
        shutil.rmtree(f"{u.LIB}/codex-acp/old")
        u.adapter_plan = lambda c, state: ("codex-acp absent -> new", "new")

        def install(version):
            os.makedirs(f"{u.LIB}/codex-acp/{version}")
            return version
        u.adapter_install = install
        u.adapter_smoke = lambda ident: None
        self.assertEqual(u.main(), 1)  # no adapter left: not a success
        self.assertFalse(os.path.lexists(f"{u.LIB}/codex-acp/current"))
        self.assertEqual(len(self.sent), 1)
        self.assertIn("was not checked", self.sent[0][1])

    def test_a_sprig_the_pair_rejects_restarts_no_agent(self):
        u = self.u
        u.sprig_plan = lambda c, state: ("sprig old -> new", "latest", None)

        def sprig_install(c):
            os.makedirs(f"{u.LIB}/sprig/new")
            return "new", "tarball-sha", "new-commit"
        u.sprig_install = sprig_install
        u.sprig_smoke = lambda: None
        restarts = []
        u.restart_agents = lambda c: restarts.append(c["IDLE_WAIT_MINUTES"]) or []
        self.assertEqual(u.main(), 1)
        self.assertEqual(restarts, [])  # rejected before any agent moved onto it
        self.assertEqual(os.readlink(f"{u.LIB}/sprig/current"), "old")

    def test_a_sprig_whose_agents_fail_is_restarted_back(self):
        u = self.u
        u.FAIL = ""
        u.sprig_plan = lambda c, state: ("sprig old -> new", "latest", None)

        def sprig_install(c):
            os.makedirs(f"{u.LIB}/sprig/new")
            return "new", "tarball-sha", "new-commit"
        u.sprig_install = sprig_install
        u.sprig_smoke = lambda: None
        u.pair_smoke = lambda: True
        restarts = []
        u.restart_agents = lambda c: restarts.append(c["IDLE_WAIT_MINUTES"]) or ["buzz-agent@x.service"]
        u.agents_healthy = lambda units: (_ for _ in ()).throw(RuntimeError("not running steadily"))
        self.assertEqual(u.main(), 0)
        self.assertEqual(restarts, ["60", "0"])  # onto the candidate, then straight back
        self.assertEqual(os.readlink(f"{u.LIB}/sprig/current"), "old")

    def test_two_rollbacks_in_one_run_are_one_alert(self):
        u = self.u
        u.sprig_plan = lambda c, state: ("sprig old -> new", "latest", None)
        u.adapter_plan = lambda c, state: ("codex-acp old -> new", "new")

        def sprig_install(c):
            os.makedirs(f"{u.LIB}/sprig/new")
            return "new", "tarball-sha", "new-commit"

        def adapter_install(version):
            os.makedirs(f"{u.LIB}/codex-acp/{version}")
            return version
        u.sprig_install, u.adapter_install = sprig_install, adapter_install
        u.sprig_smoke = lambda: None
        u.adapter_smoke = lambda ident: None
        self.assertEqual(u.main(), 1)
        self.assertEqual(len(self.sent), 1, self.sent)
        body = self.sent[0][1]
        self.assertIn("sprig new was installed", body)
        self.assertIn("codex-acp new was installed", body)
        self.assertIn("does not initialize either", body)
        self.assertEqual((os.readlink(f"{u.LIB}/sprig/current"), os.readlink(f"{u.LIB}/codex-acp/current")),
                         ("old", "old"))
        self.assertEqual(self.state()["refused"], {"sprig": "tarball-sha", "codex-acp": "new"})
        self.assertEqual(self.state()["failures"], 0)


class SameCommit(unittest.TestCase):
    """A rebuilt sprig tarball of the running commit leaves the live tree alone (review F2)."""

    def setUp(self):
        import hashlib, io, tarfile
        self.root = tempfile.mkdtemp()
        self.u = u = load_updater(self.root)
        binary = b"#!/bin/sh\necho new build\n"
        meta = {"git_sha": "abcdef1234567890", "binaries": [
            {"name": "sprig", "sha256": hashlib.sha256(binary).hexdigest()}]}
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as t:
            for name, data in (("sprig", binary), ("sprig.json", json.dumps(meta).encode())):
                info = tarfile.TarInfo(name)
                info.size, info.mode = len(data), 0o755
                t.addfile(info, io.BytesIO(data))
        tgz = buf.getvalue()
        digest = hashlib.sha256(tgz).hexdigest().encode()
        u.get = lambda url, raw=False, timeout=30: digest + b"  x\n" if url.endswith(".sha256") else tgz
        os.makedirs(f"{u.LIB}/sprig/abcdef123456")
        with open(f"{u.LIB}/sprig/abcdef123456/sprig", "w") as f:
            f.write("running build")
        self.conf = {"SPRIG_TARGET": "x86_64-unknown-linux-musl"}

    def tearDown(self):
        shutil.rmtree(self.root)

    def test_the_running_tree_stays(self):
        os.symlink("abcdef123456", f"{self.u.LIB}/sprig/current")
        self.assertEqual(self.u.sprig_install(self.conf)[0], "abcdef123456")
        with open(f"{self.u.LIB}/sprig/abcdef123456/sprig") as f:
            self.assertEqual(f.read(), "running build")

    def test_a_tree_not_running_is_replaced(self):
        os.makedirs(f"{self.u.LIB}/sprig/other")
        os.symlink("other", f"{self.u.LIB}/sprig/current")
        self.assertEqual(self.u.sprig_install(self.conf)[0], "abcdef123456")
        with open(f"{self.u.LIB}/sprig/abcdef123456/sprig") as f:
            self.assertEqual(f.read(), "#!/bin/sh\necho new build\n")


if __name__ == "__main__":
    unittest.main()
