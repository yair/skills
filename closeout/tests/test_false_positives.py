"""Regression tests for closeout check false positives (Engine 98c99673).

Hermetic: a temporary HOME, a fake `engine` on PATH, no network. Run from the
skill directory:  python3 -B -m unittest discover -s tests
"""

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "scripts", "closeout")

TASK_OPEN = "11111111-2222-4333-8444-555555555555"
TASK_DONE = "c459ff19-8add-4d9a-83d9-06913ca7ccde"
CHANGE = "97623d1a-f325-4f39-ade9-0c47f49e06fe"
INBOX = "180c5638-4440-5914-8cea-61825678d3a0"
LOCUS = "daf87105-4fd9-54a4-99f1-d4bb04166f5f"

FAKE_ENGINE = r'''#!/usr/bin/env python3
import json, os, sys
db = json.load(open(os.environ["FAKE_ENGINE_DB"]))
if db.get("down"):
    sys.stderr.write("engine: connection refused\n"); sys.exit(1)
a = sys.argv[1:]
def find(kind, key):
    hits = [x for x in db[kind] if x["id"].startswith(key)]
    if len(hits) != 1:
        sys.stderr.write(f"engine: no {kind[:-1] if kind == 'tasks' else 'mr'} entry matching '{key}'\n"); sys.exit(1)
    print(json.dumps(hits[0]))
if a[:2] == ["task", "show"]: find("tasks", a[2])
elif a[:2] == ["mr", "show"]: find("mrs", a[2])
elif a[:2] == ["mr", "list"]: print(json.dumps(db["mrs"]))
elif a[:3] == ["repo", "lock", "status"]: print(json.dumps({"locks": []}))
else: sys.exit(2)
'''

# The tail of a real `engine grab ... | tail -30`: the task's own id was cut
# off, the follow inbox (a T3 thread id) survived.
GRAB_TAIL = textwrap.dedent(f'''\
      "target_locus_id": "{LOCUS}",
      "operational": true
    }},
    "follow": {{
      "inbox": "{INBOX}",
      "events": ["landed", "done"],
      "source": "grab"
    }}
  }}''')

# T3 0.1.13's launcher script (CLAUDE_GROUP_WATCH_SCRIPT), as the forked
# watchdog's argv shows it; and the 0.1.2 one.
WATCH_0113 = ("read -r _ <&4 || exit 1\nexec 4<&-\n"
              "{ trap '' TERM; read -r _ <&3; kill -TERM 0; sleep 5; kill -KILL 0; } </dev/null >/dev/null 2>&1 &\n"
              'cd -P -- "$1" || exit 125\nshift\nexec "$@" 3<&-')
WATCH_012 = ("{ trap '' TERM; read -r _ <&3; kill -TERM 0; sleep 5; kill -KILL 0; } </dev/null >/dev/null 2>&1 &\n"
             'cd -P -- "$1" || exit 125\nshift\nexec "$@" 3<&-')


def load():
    loader = importlib.machinery.SourceFileLoader("closeout_under_test", SCRIPT)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = dict(os.environ)
        os.environ["HOME"] = self.tmp.name
        bindir = os.path.join(self.tmp.name, "bin")
        os.makedirs(bindir)
        eng = os.path.join(bindir, "engine")
        with open(eng, "w") as f:
            f.write(FAKE_ENGINE)
        os.chmod(eng, 0o755)
        os.environ["PATH"] = bindir + ":" + os.environ["PATH"]
        self.db = os.path.join(self.tmp.name, "engine.json")
        os.environ["FAKE_ENGINE_DB"] = self.db
        self.set_db(tasks=[
            {"id": TASK_OPEN, "title": "open work", "status": "in-progress", "claimed_by": "claude"},
            {"id": TASK_DONE, "title": "finished work", "status": "done", "claimed_by": "claude"},
        ], mrs=[
            {"id": CHANGE, "task_id": TASK_DONE, "status": "landed"},
        ])
        self.co = load()

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.env)
        self.tmp.cleanup()

    def set_db(self, **db):
        with open(self.db, "w") as f:
            json.dump(db, f)

    def session(self, *cmds):
        s = self.co.Session("claude", "s", "s")
        s.commands = [self.co.Command(c, 0.0, "/", output=o) for c, o in cmds]
        return s

    def engine_items(self, sess):
        rep = self.co.Report([])
        self.co.check_engine(sess, rep, "claude")
        return [(i.level, i.key, i.text) for i in rep.items]


class InboxIdIsNotATask(Base):
    """Case 1: the follow inbox (the T3 thread id) in grab's output."""

    def test_tailed_grab_does_not_claim_the_inbox(self):
        sess = self.session(("engine grab --title x --by claude --repo r | tail -30", GRAB_TAIL))
        acted, _, guessed = self.co.session_engine_ids(sess)
        self.assertNotIn(INBOX, acted)
        items = self.engine_items(sess)
        self.assertFalse([i for i in items if i[0] == "FAIL"], items)

    def test_grab_with_its_id_still_claims_the_task(self):
        out = json.dumps({"ok": True, "id": TASK_OPEN, "follow": {"inbox": INBOX}}, indent=1)
        sess = self.session(("engine grab --title x --by claude", out))
        acted, _, _ = self.co.session_engine_ids(sess)
        self.assertEqual(acted, {TASK_OPEN})
        items = self.engine_items(sess)
        self.assertIn("FAIL", [i[0] for i in items if i[1] == TASK_OPEN])

    def test_hook_url_ids_are_never_tasks(self):
        out = f'{{"id": "{INBOX}"}}  http://h:3773/api/hooks/{INBOX}/tok'
        sess = self.session(("engine grab --title x --by claude", out))
        acted, _, _ = self.co.session_engine_ids(sess)
        self.assertNotIn(INBOX, acted)


class ChangeIdResolvesThroughItsTask(Base):
    """Case 2: `engine submit <change id>`."""

    def test_landed_change_of_done_task_is_ok(self):
        sess = self.session(("engine submit 97623d1a --by claude --lineage claude", ""))
        items = self.engine_items(sess)
        self.assertFalse([i for i in items if i[0] == "FAIL"], items)
        self.assertIn(("OK", TASK_DONE), [(i[0], i[1]) for i in items])

    def test_task_and_its_change_report_once(self):
        sess = self.session(("engine submit c459ff19 --by claude", ""),
                            ("engine submit 97623d1a --by claude", ""))
        items = [i for i in self.engine_items(sess) if i[1] == TASK_DONE]
        self.assertEqual(len(items), 1, items)

    def test_change_of_open_task_still_blocks(self):
        self.set_db(tasks=[{"id": TASK_OPEN, "title": "open work", "status": "in-progress", "claimed_by": "claude"}],
                    mrs=[{"id": CHANGE, "task_id": TASK_OPEN, "status": "in-review", "reviewer_verdict": None}])
        sess = self.session(("engine submit 97623d1a --by claude", ""))
        items = self.engine_items(sess)
        self.assertIn(("FAIL", CHANGE), [(i[0], i[1]) for i in items])


class RealEngineWorkStillBlocks(Base):
    """A3, engine side."""

    def test_claimed_open_task_without_change_fails(self):
        sess = self.session((f"engine task claim {TASK_OPEN[:8]} --by claude", ""))
        items = self.engine_items(sess)
        self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in items])

    def test_unreachable_engine_still_fails(self):
        self.set_db(down=True)
        sess = self.session((f"engine task claim {TASK_OPEN[:8]} --by claude", ""))
        items = self.engine_items(sess)
        self.assertIn("FAIL", [i[0] for i in items], items)

    def test_id_engine_does_not_know_is_info(self):
        sess = self.session(("engine task claim deadbeef --by claude", ""))
        items = self.engine_items(sess)
        self.assertEqual([i[0] for i in items if i[1] == "deadbeef"], ["INFO"])


class Processes(Base):
    """Case 3 and A3, process side: real children of this test process."""

    def spawn(self, script):
        p = subprocess.Popen(["/bin/sh", "-c", script], start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (p.kill(), p.wait()))
        return p.pid

    def procs(self):
        time.sleep(0.2)
        rep = self.co.Report([])
        self.co.check_processes(self.co.Session("claude", "s", "s"), rep, os.getpid())
        return {i.key for i in rep.items if i.level == "FAIL"}

    def test_t3_watchdog_is_not_a_job(self):
        # The watchdog text is never reached: `exit` comes first.
        a = self.spawn("sleep 30\nexit 0\n" + WATCH_0113)
        b = self.spawn("sleep 30\nexit 0\n" + WATCH_012)
        self.assertFalse(self.procs() & {f"pid:{a}", f"pid:{b}"})

    def test_matcher(self):
        me = os.getpid()
        pid = self.spawn("sleep 30\nexit 0\n" + WATCH_0113)
        time.sleep(0.1)
        self.assertTrue(self.co.t3_group_watch(pid, ["/bin/sh", "-c", WATCH_0113], me))
        self.assertFalse(self.co.t3_group_watch(pid, ["/bin/sh", "-c", "sleep 30"], me))

    def test_background_job_still_fails(self):
        pid = self.spawn("sleep 30; true")
        self.assertIn(f"pid:{pid}", self.procs())


if __name__ == "__main__":
    unittest.main()
