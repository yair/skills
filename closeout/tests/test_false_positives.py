"""Regression tests for closeout check false positives (Engine 98c99673).

Hermetic: a temporary HOME, a fake `engine` on PATH, no network. Run from the
skill directory:  python3 -B -m unittest discover -s tests
"""

import fcntl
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
OTHER = "22222222-3333-4444-8555-666666666666"
OTHER_CHANGE = "33333333-4444-4555-8666-777777777777"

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
elif a[:2] == ["mr", "list"]:
    if db.get("mr_list_fails"): sys.stderr.write("engine: timed out\n"); sys.exit(1)
    print(json.dumps([m for m in db["mrs"] if not m.get("hidden_from_list")]))
elif a[:2] == ["task", "list"]:
    print(json.dumps([t for t in db["tasks"] if t["status"] not in ("done", "abandoned")]))
elif a[:3] == ["repo", "lock", "status"]: print(json.dumps({"locks": []}))
elif a[:2] == ["task", "follows"]:
    if db.get("follows_fail"): sys.stderr.write("engine: timed out\n"); sys.exit(1)
    print(json.dumps({"follows": db.get("follows", [])}))
elif a[:2] == ["repo", "show"]:
    r = db.get("repos", {}).get(a[2])
    if r is None: sys.stderr.write("engine: no repo entry matching '%s'\n" % a[2]); sys.exit(1)
    print(json.dumps(r))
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

# T3 0.1.17's launcher script (CLAUDE_GROUP_WATCH_SCRIPT), as the forked
# watchdog's argv shows it; and the 0.1.13 and 0.1.2 ones.
WATCH_0117 = ("read -r _ <&4 || exit 1\nexec 4<&-\n"
              "{ trap '' TERM; PATH=/usr/bin:/bin${PATH:+:$PATH}; read -r _ <&3; kill -TERM 0; sleep 5; kill -KILL 0; } </dev/null >/dev/null 2>&1 &\n"
              'cd -P -- "$1" || exit 125\nshift\nexec "$@" 3<&-')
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

    def task_ids(self, sess):
        """Every task id the checker would examine: what the session acted
        on, plus what its grabs made."""
        acted, _, calls = self.co.session_engine_ids(sess)
        return acted | self.co.grab_tasks(calls, self.co.Report([]))

    def engine_items(self, sess):
        rep = self.co.Report([])
        self.co.check_engine(sess, rep, "claude")
        return [(i.level, i.key, i.text) for i in rep.items]


class InboxIdIsNotATask(Base):
    """Case 1: the follow inbox (the T3 thread id) in grab's output."""

    def test_tailed_grab_does_not_claim_the_inbox(self):
        sess = self.session(("engine grab --title x --by claude --repo r | tail -30", GRAB_TAIL))
        items = self.engine_items(sess)
        self.assertNotIn(INBOX, [i[1] for i in items])
        self.assertFalse([i for i in items if i[0] == "FAIL"], items)

    def test_grab_with_its_id_still_claims_the_task(self):
        # grab's real shape ("task", not "id"), followed in the same command
        # by a `task show` of another, done task (review finding F1).
        out = json.dumps({"ok": True, "task": TASK_OPEN, "worktree": "/w/x",
                          "follow": {"inbox": INBOX}}, indent=1)
        out += "\n" + json.dumps({"id": TASK_DONE, "title": "finished work", "status": "done"}, indent=1)
        sess = self.session((f"engine grab --title x --by claude && engine task show {TASK_DONE[:8]}", out))
        items = self.engine_items(sess)
        self.assertIn("FAIL", [i[0] for i in items if i[1] == TASK_OPEN])

    def test_tailed_grab_of_open_task_is_found_by_title(self):
        sess = self.session(('engine grab --title "open work" --by claude | tail -30', GRAB_TAIL))
        items = self.engine_items(sess)
        self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in items])

    def test_grab_filtered_to_its_bare_id_still_claims(self):
        # Review round 2, F3: `| jq -r .task` leaves only the UUID; the grab
        # is found by its title.
        sess = self.session(('engine grab --title "open work" --by claude | jq -r .task', TASK_OPEN + "\n"))
        items = self.engine_items(sess)
        self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in items])

    def test_filtered_grab_alone_in_its_call_is_read_by_its_bare_id(self):
        # Review round 8, F16: nothing else in the call could print an id;
        # round 16, F29: `|&` pipes too.
        for pipe in ("|", "|&"):
            for tid, level in ((TASK_OPEN, "FAIL"), (TASK_DONE, "OK")):
                sess = self.session((f'cd /w && engine grab --title "$title" --by claude {pipe} jq -r .task', tid + "\n"))
                items = self.engine_items(sess)
                self.assertIn((level, tid), [(i[0], i[1]) for i in items], pipe)
                self.assertFalse([i for i in items if i[1].startswith("grab@")], items)

    def test_filtered_unspelled_grab_beside_a_listing_blocks(self):
        sess = self.session(('engine grab --title "$title" --by claude | jq -r .task; '
                             "engine mr list | jq -r '.[].id'", TASK_OPEN + "\n" + OTHER_CHANGE + "\n"))
        items = self.engine_items(sess)
        self.assertIn("FAIL", [i[0] for i in items if i[1].startswith("grab@")], items)

    def test_abbreviated_options_still_claim(self):
        # Review round 8, F14: argparse takes unambiguous prefixes.
        full = json.dumps({"ok": True, "task": TASK_OPEN, "worktree": "/w/x"}, indent=1)
        sess = self.session(('engine grab --titl "open work" --by claude', full))
        self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in self.engine_items(sess)])
        sess = self.session(('engine grab --ti "open work" --by claude | tail -30', GRAB_TAIL))
        self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in self.engine_items(sess)])
        sess = self.session(("engine grab --hel", "usage: engine grab [-h] --title TITLE --by BY"))
        self.assertFalse([i for i in self.engine_items(sess) if i[0] == "FAIL"])

    def test_bare_id_that_is_no_task_is_not_the_grab(self):
        # Review round 9, F17.
        sess = self.session(('engine grab --title "open work" --by claude | jq -r .follow.inbox', INBOX + "\n"))
        self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in self.engine_items(sess)])
        other = "44444444-5555-4666-8777-888888888888"
        sess = self.session(('engine grab --title "open work" --by claude | jq -r .worktree_id', other + "\n"))
        self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in self.engine_items(sess)])

    def test_redirection_inside_the_command_keeps_its_arguments(self):
        # Review round 9, F18.
        sess = self.session(('engine grab 2>&1 --title "open work" --by claude | jq -r .task', TASK_OPEN + "\n"))
        self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in self.engine_items(sess)])

    def test_engine_behind_wrappers_is_read(self):
        for cmd in (f"env A=1 B=2 engine task claim {TASK_OPEN[:8]} --by claude",
                    f"timeout 60 ~/w/engine/bin/engine task claim {TASK_OPEN[:8]} --by claude",
                    f"ENGINE_X=1 nohup engine task claim {TASK_OPEN[:8]} --by claude"):
            sess = self.session((cmd, ""))
            self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in self.engine_items(sess)], cmd)
        self.assertIsNone(self.co.engine_word(["printf", "%s", "x", "engine"]))
        self.assertEqual(self.co.engine_word(["if", "!", "engine", "grab"]), (2, True))
        self.assertEqual(self.co.engine_word(["echo", "engine", "grab"]), (1, False))

    def test_substitution_in_an_assignment_keeps_the_command(self):
        # Review round 14, F25.
        for cmd in (f"TZ=$(date +%Z) engine task claim {TASK_OPEN[:8]} --by claude",
                    # review round 15, F26: a comment inside the substitution
                    f"TZ=$(printf UTC # use UTC for this invocation\n) engine task claim {TASK_OPEN[:8]} --by claude",
                    f"A=`date` B=\"$(id -u) x\" engine task claim {TASK_OPEN[:8]} --by claude"):
            sess = self.session((cmd, ""))
            self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in self.engine_items(sess)], cmd)

    def test_substitutions_collapse_to_one_unspelled_word(self):
        self.assertEqual(self.co.command_words('engine grab --title "Update $(printf docs)" --by c'),
                         ["engine", "grab", "--title", "Update $SUBST", "--by", "c"])

    def test_echoed_grab_is_no_grab(self):
        # Review round 13, F23: a preview prints, it doesn't run.
        sess = self.session(('echo engine grab --title "$title" --by claude', 'engine grab --title  --by claude\n'))
        items = self.engine_items(sess)
        self.assertFalse([i for i in items if i[0] == "FAIL"], items)

    def test_last_title_wins(self):
        # Review round 13, F24: argparse keeps the last occurrence.
        sess = self.session(('engine grab --title "default title" --by claude --title "open work" | tail -30', GRAB_TAIL))
        self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in self.engine_items(sess)])

    def test_claim_in_a_later_pipeline_stage_still_claims(self):
        # Review round 16, F28.
        sess = self.session((f"true | engine task claim {TASK_OPEN[:8]} --by claude", ""))
        self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in self.engine_items(sess)])

    def test_clobber_redirection_is_not_a_pipe(self):
        # Review round 17, F31.
        full = json.dumps({"ok": True, "task": TASK_OPEN, "worktree": "/w/x"}, indent=1)
        sess = self.session(('2>|/dev/null engine grab --title "open work" --by claude', full))
        self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in self.engine_items(sess)])

    def test_grab_through_xargs_counts_its_result(self):
        # Review round 17, F32: a result counts; a preview still doesn't block.
        full = json.dumps({"ok": True, "task": TASK_OPEN, "worktree": "/w/x"}, indent=1)
        sess = self.session(("xargs engine grab --by claude --title <<< '\"open work\"'", full))
        self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in self.engine_items(sess)])
        # review round 18, F33: filtered to its bare id
        sess = self.session(("xargs engine grab --by claude --title <<< '\"open work\"' | jq -r .task", TASK_OPEN + "\n"))
        self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in self.engine_items(sess)])

    def test_claim_after_a_stderr_pipe_still_claims(self):
        sess = self.session((f"echo y |& engine task claim {TASK_OPEN[:8]} --by claude | tail -1", ""))
        self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in self.engine_items(sess)])

    def test_split_pipeline(self):
        sp = self.co.split_pipeline
        self.assertEqual(sp('a "x|y" | b $(c | d) |& e'), ['a "x|y" ', ' b $(c | d) ', ' e'])
        self.assertEqual(self.co.split_segments("a |& b; c"), ["a |& b", " c"])

    def test_claim_inside_a_conditional_still_claims(self):
        # Review round 12, F22.
        for cmd in (f"if engine task claim {TASK_OPEN[:8]} --by claude; then true; fi",
                    f"if ! engine task claim {TASK_OPEN[:8]} --by claude; then echo no; fi",
                    f"while engine task claim {TASK_OPEN[:8]} --by claude; do break; done"):
            sess = self.session((cmd, ""))
            self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in self.engine_items(sess)], cmd)

    def test_numeric_argument_before_a_redirection_stays(self):
        # Review round 11, F21: whitespace separates it from `>`.
        sess = self.session(("engine task claim 11111111 >/dev/null --by claude", ""))
        self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in self.engine_items(sess)])

    def test_redirections_are_dropped_with_their_targets(self):
        self.assertEqual(self.co.command_words("engine task claim 11111111 2>&1 >/dev/null --by c 1>&2"),
                         ["engine", "task", "claim", "11111111", "--by", "c"])
        self.assertEqual(self.co.command_words('engine grab --title "fix 2>1 bug" --by c'),
                         ["engine", "grab", "--title", "fix 2>1 bug", "--by", "c"])
        sess = self.session((f"engine task claim 2>/dev/null {TASK_OPEN[:8]} --by claude", ""))
        self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in self.engine_items(sess)])
        self.assertEqual(self.co.command_words("engine grab 2>&1 --title 'a b' --by c >/tmp/x | tail"),
                         ["engine", "grab", "--title", "a b", "--by", "c"])

    def test_split_segments(self):
        sp = self.co.split_segments
        self.assertEqual(sp('engine grab --title "Fix; tidy && go" --by c; echo x'),
                         ['engine grab --title "Fix; tidy && go" --by c', ' echo x'])
        self.assertEqual(sp("engine grab \\\n  --title a \\\n  --by c"), ["engine grab    --title a    --by c"])
        self.assertEqual([x.strip() for x in sp('T=$(engine grab --title a --by c | jq -r .task) && echo "$T"')],
                         ["T=$(engine grab --title a --by c | jq -r .task)", 'echo "$T"', "engine grab --title a --by c | jq -r .task"])
        self.assertEqual(sp("echo 'a;b $(x)'; y 2>&1 &"), ["echo 'a;b $(x)'", " y 2>&1 "])
        # review round 10: a substitution inside a quoted argument, and an
        # apostrophe in a comment
        self.assertEqual(sp('engine grab --title "Update $(printf docs; true)" --by c'),
                         ['engine grab --title "Update $(printf docs; true)" --by c', "printf docs", " true"])
        self.assertEqual(sp("# Don't create a duplicate\nengine task claim 1111 --by c # it's mine"),
                         ["engine task claim 1111 --by c "])
        self.assertEqual(sp("a --title=Fix#123 # c; b"), ["a --title=Fix#123 "])
        self.assertEqual(sp("a '# not' \"# not\" b#c #x"), ["a '# not' \"# not\" b#c "])
        self.assertEqual(sp("echo `engine task show x`; y"), ["echo `engine task show x`", " y", "engine task show x"])

    def test_substitution_in_a_quoted_title_keeps_the_grab(self):
        # Review round 10, F19.
        full = json.dumps({"ok": True, "task": TASK_OPEN, "worktree": "/w/x"}, indent=1)
        sess = self.session(('engine grab --title "Update $(printf docs)" --by claude', full))
        self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in self.engine_items(sess)])

    def test_apostrophe_in_a_comment_hides_nothing(self):
        # Review round 10, F20.
        sess = self.session((f"# Don't create a duplicate task\nengine task claim {TASK_OPEN[:8]} --by claude", ""))
        self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in self.engine_items(sess)])

    def test_grab_forms_agents_write_still_claim(self):
        full = json.dumps({"ok": True, "task": TASK_OPEN, "worktree": "/w/x"}, indent=1)
        for cmd, out in (('engine grab --title "open work" --by claude; true # semicolon-safe', full),
                         ("engine grab \\\n  --title 'open work' \\\n  --by claude | tail -30", GRAB_TAIL),
                         ('T=$(engine grab --title "open work" --by claude | jq -r .task); echo "$T"', TASK_OPEN + "\n"),
                         ('engine grab --title "open; work" --by claude', full)):
            sess = self.session((cmd, out))
            self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in self.engine_items(sess)], cmd)

    def test_leading_redirection_is_not_the_command(self):
        # Review round 8, F15.
        for cmd in (f"2>&1 engine task claim {TASK_OPEN[:8]} --by claude",
                    f">/tmp/x 2>&1 engine task claim {TASK_OPEN[:8]} --by claude | tail -1",
                    f"( 2>/dev/null engine task claim {TASK_OPEN[:8]} --by claude )"):
            sess = self.session((cmd, ""))
            self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in self.engine_items(sess)], cmd)

    def test_grab_with_a_comment_mentioning_help_still_claims(self):
        # Review round 3, F5: a shell comment is not an argument.
        out = json.dumps({"ok": True, "task": TASK_OPEN, "worktree": "/w/x"}, indent=1)
        sess = self.session(('engine grab --title "open work" --by claude # see engine grab --help', out))
        items = self.engine_items(sess)
        self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in items])

    def test_grab_piped_through_a_help_grep_still_claims(self):
        out = json.dumps({"ok": True, "task": TASK_OPEN, "worktree": "/w/x"}, indent=1)
        sess = self.session(('engine grab --title "open work" --by claude 2>&1 | grep -v -- --help', out))
        items = self.engine_items(sess)
        self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in items])

    def test_engine_in_a_subshell_is_still_read(self):
        sess = self.session((f"( engine task claim {TASK_OPEN[:8]} --by claude 2>&1 | tail -3 )", ""),
                            (f"(engine submit 97623d1a --by claude)", ""))
        self.assertEqual(self.co.session_engine_ids(sess)[0], {TASK_OPEN[:8], "97623d1a"})

    def test_grab_returning_its_task_claims_whatever_the_arguments(self):
        # Review round 4, F7: grab's answer comes before any reading of its
        # arguments, which a `#` inside a word or an array can hide.
        out = json.dumps({"ok": True, "task": TASK_OPEN, "worktree": "/w/x"}, indent=1)
        for cmd in ("engine grab --title=Fix#123 --by claude",
                    'engine grab "${grab_args[@]}"'):
            sess = self.session((cmd, out))
            items = self.engine_items(sess)
            self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in items], cmd)

    def test_grab_result_beats_other_task_keys_and_two_grabs_count(self):
        unfollow = json.dumps({"ok": True, "task": TASK_DONE, "inbox": INBOX, "closed_reason": "unfollowed"}, indent=1)
        grab = lambda t: json.dumps({"ok": True, "task": t, "worktree": "/w/x", "follow": {"inbox": INBOX}}, indent=1)
        sess = self.session((f"engine task unfollow {TASK_DONE[:8]} --by claude; "
                             "engine grab --title a --by claude; engine grab --title b --by claude",
                             unfollow + "\n" + grab(TASK_OPEN) + "\n" + grab(OTHER)))
        self.assertEqual(self.task_ids(sess), {TASK_OPEN, OTHER})  # unfollow acts on no claim

    def test_bare_and_full_grab_results_in_one_call_both_count(self):
        # Review round 5, F10.
        full_done = json.dumps({"ok": True, "task": TASK_DONE, "worktree": "/w/x"}, indent=1)
        sess = self.session(('engine grab --title "open work" --by claude | jq -r .task; '
                             'engine grab --title "finished work" --by claude', TASK_OPEN + "\n" + full_done))
        items = self.engine_items(sess)
        self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in items])

    def test_bare_ids_of_a_listing_are_not_the_grabs(self):
        # Review round 6, F11: `engine mr list | jq -r '.[].id'` next to a grab.
        self.set_db(tasks=[
            {"id": TASK_DONE, "title": "finished work", "status": "done", "claimed_by": "claude"},
            {"id": OTHER, "title": "theirs", "status": "in-review", "claimed_by": "someone-else"},
        ], mrs=[{"id": OTHER_CHANGE, "task_id": OTHER, "status": "in-review", "reviewer_verdict": None}])
        full_done = json.dumps({"ok": True, "task": TASK_DONE, "worktree": "/w/x"}, indent=1)
        sess = self.session(("engine grab --title 'finished work' --by claude; engine mr list | jq -r '.[].id'",
                             full_done + "\n" + OTHER_CHANGE + "\n" + OTHER + "\n"))
        items = self.engine_items(sess)
        self.assertFalse([i for i in items if i[0] == "FAIL"], items)

    def test_here_document_is_not_commands(self):
        sess = self.session(("python3 - <<'EOF'\nx = 'engine grab --title \"$t\" --by claude'\nengine task claim deadbeef --by claude\nEOF\necho done", "done"))
        acted, _, calls = self.co.session_engine_ids(sess)
        self.assertEqual((acted, calls), (set(), []))

    def test_queue_listing_beside_a_grab_is_not_its_result(self):
        # Review round 7, F13: the listed task is held under the same actor.
        self.set_db(tasks=[
            {"id": TASK_DONE, "title": "finished work", "status": "done", "claimed_by": "claude"},
            {"id": OTHER, "title": "theirs", "status": "in-review", "claimed_by": "claude"},
        ], mrs=[{"id": OTHER_CHANGE, "task_id": OTHER, "status": "in-review", "reviewer_verdict": None}])
        full_done = json.dumps({"ok": True, "task": TASK_DONE, "worktree": "/w/x"}, indent=1)
        sess = self.session(("engine grab --title 'finished work' --by claude; "
                             "engine task list --status in-review | jq -r '.[].id'", full_done + "\n" + OTHER + "\n"))
        items = self.engine_items(sess)
        self.assertFalse([i for i in items if i[0] == "FAIL"], items)

    def test_refusal_of_an_unrunnable_grab_counts_once(self):
        # Review round 7, F12.
        sess = self.session(('engine grab --title "open work" --by claude | tail -30; '
                             'engine grab --title incomplete 2>&1 | tail -1',
                             GRAB_TAIL + "\nengine grab: error: the following arguments are required: --by\n"))
        items = self.engine_items(sess)
        self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in items])

    def test_one_of_two_grabs_cut_off_is_found_by_title(self):
        full_done = json.dumps({"ok": True, "task": TASK_DONE, "worktree": "/w/x"}, indent=1)
        sess = self.session(('engine grab --title "finished work" --by claude; '
                             'engine grab --title "open work" --by claude | tail -30', full_done + "\n" + GRAB_TAIL))
        items = self.engine_items(sess)
        self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in items])

    def test_tailed_grab_with_hash_in_title_is_found(self):
        self.set_db(tasks=[{"id": TASK_OPEN, "title": "Fix#123", "status": "claimed", "claimed_by": "claude"}], mrs=[])
        sess = self.session(("engine grab --title=Fix#123 --by claude | tail -30  # tail it", GRAB_TAIL))
        items = self.engine_items(sess)
        self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in items])

    def test_tailed_grab_from_an_array_blocks(self):
        sess = self.session(('engine grab "${grab_args[@]}" | tail -30', GRAB_TAIL))
        items = self.engine_items(sess)
        self.assertEqual([i[0] for i in items if i[1].startswith("grab@")], ["FAIL"], items)

    def test_grab_without_required_options_is_no_grab(self):
        # argparse refuses it even when `| head` hides the refusal.
        sess = self.session(("engine grab --by x 2>&1 | head -3; engine grab --title 2>&1 | tail -1",
                             "usage: engine grab [-h] --title TITLE --by BY\n"
                             "engine grab: error: argument --title: expected one argument\n"))
        items = self.engine_items(sess)
        self.assertFalse([i for i in items if i[0] == "FAIL"], items)

    def test_refused_grab_is_no_grab(self):
        out = "usage: engine grab [-h] --title TITLE --by BY\nengine grab: error: the following arguments are required: --by\n"
        sess = self.session(("engine grab --title x", out))
        items = self.engine_items(sess)
        self.assertFalse([i for i in items if i[0] == "FAIL"], items)

    def test_titles_differing_inside_are_different(self):
        # Review round 4, F8: engine trims the ends only.
        self.set_db(tasks=[
            {"id": TASK_DONE, "title": "open work", "status": "done", "claimed_by": "claude"},
            {"id": OTHER, "title": "open  work", "status": "claimed", "claimed_by": "claude"},
        ], mrs=[])
        sess = self.session(('engine grab --title "open work" --by claude | tail -30', GRAB_TAIL))
        items = self.engine_items(sess)
        self.assertFalse([i for i in items if i[0] == "FAIL"], items)

    def test_tailed_grab_with_padded_title_is_found(self):
        # Review round 3, F6: engine trims the title it stores.
        sess = self.session(('engine grab --title " open work " --by claude | tail -30', GRAB_TAIL))
        items = self.engine_items(sess)
        self.assertIn(("FAIL", TASK_OPEN), [(i[0], i[1]) for i in items])

    def test_grab_help_is_no_grab(self):
        sess = self.session(("engine grab --help 2>&1 | head -40", "usage: engine grab [-h] --title TITLE --by BY"))
        items = self.engine_items(sess)
        self.assertFalse([i for i in items if i[0] == "FAIL"], items)

    def test_unidentifiable_grab_blocks(self):
        sess = self.session(('engine grab --title "$title" --by claude | tail -30', GRAB_TAIL))
        items = self.engine_items(sess)
        self.assertEqual([i[0] for i in items if i[1].startswith("grab@")], ["FAIL"], items)

    def test_same_title_task_of_another_actor_is_not_ours(self):
        # Review round 2, F4: title alone doesn't make a task this session's.
        self.set_db(tasks=[
            {"id": TASK_DONE, "title": "finished work", "status": "done", "claimed_by": "claude"},
            {"id": OTHER, "title": "finished work", "status": "in-review", "claimed_by": "someone-else"},
        ], mrs=[{"id": OTHER_CHANGE, "task_id": OTHER, "status": "in-review", "reviewer_verdict": None}])
        sess = self.session(('engine grab --title "finished work" --by claude | tail -30', GRAB_TAIL))
        items = self.engine_items(sess)
        self.assertFalse([i for i in items if i[0] == "FAIL"], items)

    def test_tailed_grab_of_finished_task_is_clean(self):
        sess = self.session(('engine grab --title "finished work" --by claude | tail -30', GRAB_TAIL))
        items = self.engine_items(sess)
        self.assertFalse([i for i in items if i[0] == "FAIL"], items)

    def test_hook_url_ids_are_never_tasks(self):
        out = f'{{"task": "{INBOX}"}}  http://h:3773/api/hooks/{INBOX}/tok'
        sess = self.session(("engine grab --title x --by claude", out))
        acted = self.task_ids(sess)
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

    def test_change_awaiting_its_push_blocks(self):
        # Review round 19, F35: whoever holds the task.
        self.set_db(tasks=[{"id": TASK_OPEN, "title": "open work", "status": "in-review", "claimed_by": None}],
                    mrs=[{"id": CHANGE, "task_id": TASK_OPEN, "status": "landed-unpushed"}])
        sess = self.session(("engine submit 97623d1a --by claude", ""))
        self.assertIn("FAIL", [i[0] for i in self.engine_items(sess)])

    def test_landed_change_whose_push_failed_blocks(self):
        self.set_db(tasks=[{"id": TASK_OPEN, "title": "open work", "status": "in-review", "claimed_by": None,
                            "events": [{"action": "mr-landed", "detail": {"mr": CHANGE}},
                                       {"action": "push-failed", "detail": {"mr": CHANGE}}]}],
                    mrs=[{"id": CHANGE, "task_id": TASK_OPEN, "status": "landed", "hidden_from_list": True}])
        sess = self.session(("engine submit 97623d1a --by claude", ""))
        self.assertIn("FAIL", [i[0] for i in self.engine_items(sess)])

    def test_failed_push_of_a_repo_that_no_longer_requires_it_is_info(self):
        # Follow-up 61167fbf, review finding F37.
        events = [{"action": "mr-landed", "detail": {"mr": CHANGE}}, {"action": "push-failed", "detail": {"mr": CHANGE}}]
        for policy, level in (({"push_on_land": False}, "INFO"), ({"push_on_land": True}, "FAIL"), (None, "FAIL")):
            self.set_db(tasks=[{"id": TASK_DONE, "title": "finished work", "status": "done", "claimed_by": "claude",
                                "events": events}],
                        mrs=[{"id": CHANGE, "task_id": TASK_DONE, "status": "landed", "repo": "r",
                              "hidden_from_list": True}],
                        repos={"r": policy} if policy else {})
            sess = self.session(("engine submit 97623d1a --by claude", ""))
            self.assertIn((level, CHANGE), [(i[0], i[1]) for i in self.engine_items(sess)], policy)

    def test_change_reached_by_id_blocks_when_mr_list_fails(self):
        # Follow-up 61167fbf, review finding F38.
        self.set_db(tasks=[{"id": TASK_OPEN, "title": "open work", "status": "in-review", "claimed_by": None}],
                    mrs=[{"id": CHANGE, "task_id": TASK_OPEN, "status": "in-review", "reviewer_verdict": None}],
                    mr_list_fails=True)
        sess = self.session(("engine submit 97623d1a --by claude", ""))
        items = self.engine_items(sess)
        self.assertIn(("FAIL", CHANGE), [(i[0], i[1]) for i in items])
        self.assertIn("mr-list", [i[1] for i in items])

    def test_task_and_its_change_by_id_block_when_mr_list_fails(self):
        # Follow-up review F1: the task id sorts before its change id.
        task = "0" + TASK_OPEN[1:]
        self.set_db(tasks=[{"id": task, "title": "open work", "status": "in-review", "claimed_by": None}],
                    mrs=[{"id": CHANGE, "task_id": task, "status": "in-review", "reviewer_verdict": None}],
                    mr_list_fails=True)
        sess = self.session((f"engine task comment {task[:8]} --by claude --body x", ""),
                            ("engine submit 97623d1a --by claude", ""))
        self.assertIn(("FAIL", CHANGE), [(i[0], i[1]) for i in self.engine_items(sess)])

    def test_landed_change_whose_push_failed_blocks_until_reconciled(self):
        # Review round 20, F36: `landed`, but its latest publication event
        # is push-failed. `mr list` omits landed rows; `mr show` has it.
        failed = {"action": "push-failed", "detail": {"mr": CHANGE}}
        for events, blocks in (([{"action": "mr-landed", "detail": {"mr": CHANGE}}, failed], True),
                               ([failed, {"action": "pushed", "detail": {"mr": CHANGE}}], False),
                               ([failed, {"action": "mr-landed", "detail": {"mr": CHANGE, "settled": "x"}}], False)):
            self.set_db(tasks=[{"id": TASK_OPEN, "title": "open work", "status": "in-review", "claimed_by": None,
                                "events": events}],
                        mrs=[{"id": CHANGE, "task_id": TASK_OPEN, "status": "landed", "hidden_from_list": True}])
            sess = self.session(("engine submit 97623d1a --by claude", ""))
            fails = [i for i in self.engine_items(sess) if i[0] == "FAIL"]
            self.assertEqual(bool(fails), blocks, (events, fails))

    def test_change_awaiting_its_push_is_named(self):
        self.set_db(tasks=[{"id": TASK_OPEN, "title": "open work", "status": "in-review", "claimed_by": None}],
                    mrs=[{"id": CHANGE, "task_id": TASK_OPEN, "status": "landed-unpushed"}])
        sess = self.session(("engine submit 97623d1a --by claude", ""))
        self.assertIn(("FAIL", CHANGE), [(i[0], i[1]) for i in self.engine_items(sess)])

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
    """Case 3 and A3, process side: real processes."""

    def spawn(self, argv, preexec_fn=None):
        # close_fds would close the launcher's fds 3 and 4 after preexec_fn;
        # every other fd here is close-on-exec anyway.
        p = subprocess.Popen(argv, start_new_session=True, preexec_fn=preexec_fn, close_fds=preexec_fn is None,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        def stop():
            try:
                os.killpg(p.pid, 9)  # its own session: the shell and its children
            except ProcessLookupError:
                pass
            p.wait()
        self.addCleanup(stop)
        return p.pid

    def launch_like_t3(self, script):
        """Run T3's launcher script as T3 does: `sh -c SCRIPT t3-claude CWD
        AGENT...`, with the handshake on fd 4 and the watchdog's pipe on fd 3.
        The launched pid execs into the stand-in agent (sleep), and the forked
        watchdog stays its child with the launcher's argv. It runs in its own
        session, so the watchdog's `kill -TERM 0` reaches only its group: when
        the test ends, closing fd 3 makes it stop the stand-in agent."""
        r3, w3 = os.pipe()
        r4, w4 = os.pipe()
        os.write(w4, b"go\n")
        os.close(w4)

        def fds():
            # Move both ends clear of 3 and 4 first: either may already sit
            # there, and dup2 onto itself would keep close-on-exec.
            hi3, hi4 = fcntl.fcntl(r3, fcntl.F_DUPFD, 10), fcntl.fcntl(r4, fcntl.F_DUPFD, 10)
            os.dup2(hi3, 3)
            os.dup2(hi4, 4)
        pid = self.spawn(["/bin/sh", "-c", script, "t3-claude", self.tmp.name, "sleep", "30"], fds)
        os.close(r3)
        os.close(r4)
        self.addCleanup(os.close, w3)
        for _ in range(50):
            time.sleep(0.05)
            kids = [k for k in self.co.descendants(pid)]
            if kids:
                return pid, kids[0]
        self.fail("launcher forked no watchdog")

    def procs(self, harness):
        time.sleep(0.2)
        rep = self.co.Report([])
        self.co.check_processes(self.co.Session("claude", "s", "s"), rep, harness)
        return {i.key for i in rep.items if i.level == "FAIL"}, rep

    def test_t3_watchdog_is_not_a_job(self):
        for script in (WATCH_0117, WATCH_0113, WATCH_012):
            agent, watchdog = self.launch_like_t3(script)
            fails, rep = self.procs(agent)
            self.assertNotIn(f"pid:{watchdog}", fails)
            self.assertIn("OK", [i.level for i in rep.items])

    def test_matcher(self):
        agent, watchdog = self.launch_like_t3(WATCH_0113)
        self.assertTrue(self.co.t3_group_watch(watchdog, ["/bin/sh", "-c", WATCH_0113, "t3-claude"], agent))
        self.assertFalse(self.co.t3_group_watch(watchdog, ["/bin/sh", "-c", WATCH_0113, "x"], agent))
        self.assertFalse(self.co.t3_group_watch(watchdog, ["/bin/sh", "-c", "sleep 30"], agent))
        self.assertFalse(self.co.t3_group_watch(watchdog, ["/bin/sh", "-c", WATCH_0113, "t3-claude"], os.getpid()))

    def test_matcher_watchdog_assignments(self):
        # 0.1.17 sets PATH in the watchdog before its read. Simple assignments
        # pass; a command run there instead is not the launcher's shape.
        agent, watchdog = self.launch_like_t3(WATCH_0117)
        self.assertTrue(self.co.t3_group_watch(watchdog, ["/bin/sh", "-c", WATCH_0117, "t3-claude"], agent))
        two = WATCH_0117.replace("TERM; PATH=", "TERM; LC_ALL=C; PATH=")
        self.assertTrue(self.co.t3_group_watch(watchdog, ["/bin/sh", "-c", two, "t3-claude"], agent))
        for other in ("TERM; PATH=$(sleep 30); ", "TERM; PATH=`id`; ", "TERM; sleep 30; ",
                      "TERM; PATH=a b; ", "TERM; PATH=a|id; ", "TERM; PATH=a&&id; ",
                      "TERM; PATH=a&id; ", "TERM; PATH=a>f; ", "TERM; PATH=a<f; ",
                      "TERM; PATH=a\"; ", "TERM; PATH=a'; ", "TERM; PATH=a\\; "):
            script = WATCH_0117.replace("TERM; PATH=/usr/bin:/bin${PATH:+:$PATH}; ", other)
            self.assertNotEqual(script, WATCH_0117)
            self.assertFalse(self.co.t3_group_watch(watchdog, ["/bin/sh", "-c", script, "t3-claude"], agent), other)

    def test_job_quoting_the_watchdog_still_fails(self):
        # Review finding F2: the watchdog's text as data in an ordinary job.
        pid = self.spawn(["/bin/sh", "-c", "cat >/dev/null <<'X'\n" + WATCH_0113 + "\nX\nsleep 30; true"])
        self.assertIn(f"pid:{pid}", self.procs(os.getpid())[0])
        pid = self.spawn(["/bin/sh", "-c", "sleep 30\nexit 0\n" + WATCH_0113, "t3-claude"])
        self.assertIn(f"pid:{pid}", self.procs(os.getpid())[0])

    def test_background_job_still_fails(self):
        pid = self.spawn(["/bin/sh", "-c", "sleep 30; true"])
        self.assertIn(f"pid:{pid}", self.procs(os.getpid())[0])


if __name__ == "__main__":
    unittest.main()
