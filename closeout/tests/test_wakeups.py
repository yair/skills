"""closeout check: what can still wake a session's T3 thread after it is
settled. Hermetic: a temporary HOME holding a T3 database built here, a fake
engine and a fake crontab on PATH."""

import json
import os
import sqlite3
import subprocess
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_false_positives import SCRIPT, Base, TASK_OPEN, load  # noqa: E402

THREAD = "mcp:aaaaaaaa-1111-4222-8333-444444444444"
OTHER_THREAD = "mcp:bbbbbbbb-1111-4222-8333-444444444444"
SESSION = "c0ffee00-1111-4222-8333-444444444444"
INBOX = "dddddddd-1111-5222-8333-444444444444"
OTHER_INBOX = "eeeeeeee-1111-5222-8333-444444444444"
WEBHOOK = json.dumps({"type": "webhook", "filters": []})

SCHEMA = """
create table orchestration_v2_projection_threads (thread_id text, title text, payload_json text,
  deleted_at text, archived_at text);
create table orchestration_v2_projection_provider_threads (thread_id text, driver text, status text,
  payload_json text);
create table scheduled_tasks (task_id text, title text, enabled int, schedule_json text, thread_id text,
  next_run_at text, last_run_at text);
create table scheduled_task_webhook_deliveries (task_id text, received_at text, body text, outcome text);
create table orchestration_v2_projection_subagents (subagent_id text, thread_id text, child_thread_id text,
  status text, origin text, completed_at text);
create table workflow_runs (run_id text, workflow text, title text, status text, ended_at text,
  input_json text, subject_json text, tags_json text);
"""

FAKE_CRONTAB = '''#!/bin/sh
[ "$1" = "-l" ] || exit 2
[ -f "$FAKE_CRONTAB" ] || { echo "no crontab for $(id -un)" >&2; exit 1; }
cat "$FAKE_CRONTAB"
'''


class Wakeups(Base):
    def setUp(self):
        super().setUp()
        bindir = os.path.join(self.tmp.name, "bin")
        with open(os.path.join(bindir, "crontab"), "w") as f:
            f.write(FAKE_CRONTAB)
        os.chmod(os.path.join(bindir, "crontab"), 0o755)
        self.cron = os.path.join(self.tmp.name, "crontab.txt")
        os.environ["FAKE_CRONTAB"] = self.cron
        for k in ("T3CODE_HOME", "XDG_STATE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME"):
            os.environ.pop(k, None)
        self.runtime = os.path.join(self.tmp.name, "run")
        os.makedirs(self.runtime)
        os.environ["XDG_RUNTIME_DIR"] = self.runtime
        d = os.path.join(self.tmp.name, ".t3", "userdata")
        os.makedirs(d)
        self.t3 = os.path.join(d, "statev2.sqlite")
        con = sqlite3.connect(self.t3)
        con.executescript(SCHEMA)
        for tid, title, sid, payload in ((THREAD, "this session", SESSION, {"settledOverride": None}),
                                         (OTHER_THREAD, "another", "other-session", {})):
            con.execute("insert into orchestration_v2_projection_threads values (?,?,?,null,null)",
                        (tid, title, json.dumps(payload)))
            con.execute("insert into orchestration_v2_projection_provider_threads values (?,?,?,?)",
                        (tid, "claudeAgent", "active",
                         json.dumps({"nativeThreadRef": {"driver": "claudeAgent", "nativeId": sid}})))
        con.execute("insert into scheduled_tasks values (?,?,1,?,?,null,null)", (INBOX, "Inbox", WEBHOOK, THREAD))
        con.execute("insert into scheduled_tasks values (?,?,1,?,?,null,null)",
                    (OTHER_INBOX, "Inbox", WEBHOOK, OTHER_THREAD))
        con.commit()
        con.close()
        self.co = load()
        self.co.SYSTEM_SENDER_ROOTS = ()

    def sql(self, stmt, *args):
        con = sqlite3.connect(self.t3)
        con.execute(stmt, args)
        con.commit()
        con.close()

    def wake(self, acks=()):
        th = self.co.t3_threads().get(SESSION, {})
        rep = self.co.Report(list(acks))
        self.co.check_wakeups(self.co.Session("claude", SESSION, "s"), rep, th)
        return rep

    def keys(self, rep, level="WAKE"):
        return sorted(i.key for i in rep.items if i.level == level and not i.acked)

    # --- the T3 database itself

    def test_session_maps_to_its_thread_on_current_t3(self):
        th = self.co.t3_threads()[SESSION]
        self.assertEqual((th["thread"], th["title"], th["settled"]), (THREAD, "this session", False))

    def test_settled_and_snoozed_state_is_read(self):
        self.sql("update orchestration_v2_projection_threads set payload_json=? where thread_id=?",
                 json.dumps({"settledOverride": "settled", "snoozedUntil": "2026-12-05T12:00:00.000Z"}), THREAD)
        th = self.co.t3_threads()[SESSION]
        self.assertTrue(th["settled"])
        self.assertEqual(th["snoozed_until"], "2026-12-05T12:00:00.000Z")

    def test_legacy_database_is_still_read(self):
        os.unlink(self.t3)
        legacy = os.path.join(os.path.dirname(self.t3), "state.sqlite")
        con = sqlite3.connect(legacy)
        con.executescript("""
            create table projection_threads (thread_id text, title text, settled_at text, archived_at text,
              deleted_at text);
            create table projection_thread_sessions (thread_id text, status text, provider_session_id text,
              provider_thread_id text);
            create table provider_session_runtime (thread_id text, resume_cursor_json text);""")
        con.execute("insert into projection_threads values ('t1','old',  '2026-01-01', null, null)")
        con.execute("insert into projection_thread_sessions values ('t1','idle',?,null)", (SESSION,))
        con.commit()
        con.close()
        th = self.co.t3_threads()[SESSION]
        self.assertEqual((th["thread"], th["title"], th["settled"]), ("t1", "old", True))
        rep = self.wake()
        self.assertEqual(self.keys(rep), [])
        self.assertIn("INFO", [i.level for i in rep.items])

    def test_no_thread_is_info_not_a_blocker(self):
        rep = self.co.Report([])
        self.co.check_wakeups(self.co.Session("claude", "nobody", "s"), rep, {})
        self.assertEqual([i.level for i in rep.items], ["INFO"])

    def test_nothing_bound_is_ok(self):
        rep = self.wake()
        self.assertEqual(self.keys(rep), [])
        self.assertIn("OK", [i.level for i in rep.items])

    # --- scheduled tasks

    def test_pending_scheduled_task_is_a_wakeup_and_the_inbox_is_not(self):
        self.sql("insert into scheduled_tasks values ('s1','reminder',1,?,?,'2026-12-11T09:00:00.000Z',null)",
                 json.dumps({"type": "once", "runAt": "2026-12-11T09:00:00.000Z"}), THREAD)
        rep = self.wake()
        self.assertEqual(self.keys(rep), ["schedule:s1"])
        item = next(i for i in rep.items if i.key == "schedule:s1")
        self.assertIn("once at 2026-12-11T09:00", item.text)
        self.assertIn("delete_scheduled_task s1", item.action)

    def test_spent_paused_and_foreign_schedules_are_not_wakeups(self):
        once = json.dumps({"type": "once", "runAt": "2026-12-01T09:00:00.000Z"})
        self.sql("insert into scheduled_tasks values ('ran','done',1,?,?,null,'2026-12-01T09:00:01Z')", once, THREAD)
        self.sql("insert into scheduled_tasks values ('off','paused',0,?,?,null,null)",
                 json.dumps({"type": "interval", "everyMs": 3600000}), THREAD)
        self.sql("insert into scheduled_tasks values ('elsewhere','x',1,?,?,'2026-12-11T09:00:00Z',null)",
                 once, OTHER_THREAD)
        rep = self.wake()
        self.assertEqual(self.keys(rep), [])
        self.assertEqual(self.keys(rep, "INFO"), ["schedule:off", "schedule:ran"])

    def test_recurring_and_other_webhook_tasks_are_wakeups(self):
        self.sql("insert into scheduled_tasks values ('daily','d',1,?,?,'2026-12-06T07:00:00Z',null)",
                 json.dumps({"type": "fixed_time", "timeOfDay": "08:00"}), THREAD)
        self.sql("insert into scheduled_tasks values ('gh','GitHub hook',1,?,?,null,null)", WEBHOOK, THREAD)
        self.assertEqual(self.keys(self.wake()), ["schedule:daily", "schedule:gh"])

    # --- Engine follows

    def test_follow_on_this_threads_inbox_is_a_wakeup(self):
        self.set_db(tasks=[{"id": TASK_OPEN, "title": "open work", "status": "in-progress"}], mrs=[], follows=[
            {"task": TASK_OPEN, "inbox": INBOX, "actor": "claude", "events": ["landed", "done"]},
            {"task": TASK_OPEN, "inbox": OTHER_INBOX, "actor": "claude", "events": ["landed"]},
        ])
        rep = self.wake()
        self.assertEqual(self.keys(rep), ["follow:" + TASK_OPEN])
        item = next(i for i in rep.items if i.level == "WAKE")
        self.assertIn("open work", item.text)
        self.assertIn(f"engine task unfollow {TASK_OPEN[:8]} --by claude --inbox {INBOX}", item.action)

    def test_failed_follow_listing_is_said(self):
        self.set_db(tasks=[], mrs=[], follows_fail=True)
        rep = self.wake()
        self.assertIn("follows", self.keys(rep, "INFO"))

    # --- delegated work and workflows

    def test_running_delegate_and_workflow_are_wakeups(self):
        self.sql("insert into orchestration_v2_projection_subagents values ('n1',?,'child-1','running','t3',null)",
                 THREAD)
        self.sql("insert into orchestration_v2_projection_subagents values ('n2',?,'child-2','completed','t3',"
                 "'2026-12-01')", THREAD)
        self.sql("insert into workflow_runs values ('w1','pr-watch','watch PR 12','waiting',null,?,null,null)",
                 json.dumps({"threadId": THREAD}))
        self.sql("insert into workflow_runs values ('w2','pr-watch','old','done','2026-12-01',?,null,null)",
                 json.dumps({"threadId": THREAD}))
        self.assertEqual(self.keys(self.wake()), ["delegate:child-1", "workflow:w1"])

    # --- configured senders

    def test_cron_line_and_config_file_naming_the_thread_are_wakeups(self):
        with open(self.cron, "w") as f:
            f.write(f"# */5 * * * * gh-watch --thread {THREAD}\n"
                    f"*/15 * * * * gh-watch --thread {THREAD} --repo x\n"
                    f"0 * * * * cmd-watch --thread {OTHER_THREAD} --name y\n")
        cfg = os.path.join(self.tmp.name, ".config", "desk")
        os.makedirs(cfg)
        with open(os.path.join(cfg, "thread-id"), "w") as f:
            f.write(THREAD + "\n")
        with open(os.path.join(cfg, "other"), "w") as f:
            f.write(OTHER_THREAD + "\n")
        rep = self.wake()
        self.assertEqual(self.keys(rep), ["crontab:2", "file:" + os.path.realpath(os.path.join(cfg, "thread-id"))])

    def test_user_units_outside_dot_config_are_scanned(self):
        # Review round 3 F1: systemd also loads $XDG_DATA_HOME/systemd/user,
        # and the config directory follows $XDG_CONFIG_HOME.
        units = os.path.join(self.tmp.name, ".local", "share", "systemd", "user")
        os.makedirs(units)
        unit = os.path.join(units, "poll.service")
        with open(unit, "w") as f:
            f.write(f"[Service]\nExecStart=/usr/bin/gh-watch --thread {THREAD}\n")
        xdg = os.path.join(self.tmp.name, "xdgconf")
        os.makedirs(xdg)
        with open(os.path.join(xdg, "thread-id"), "w") as f:
            f.write(THREAD + "\n")
        os.environ["XDG_CONFIG_HOME"] = xdg
        self.assertEqual(self.keys(self.wake()),
                         ["file:" + os.path.realpath(unit), "file:" + os.path.realpath(os.path.join(xdg, "thread-id"))])
        data = os.path.join(self.tmp.name, "xdgdata", "systemd", "user")
        os.makedirs(data)
        with open(os.path.join(data, "other.timer"), "w") as f:
            f.write(f"# {INBOX}\n")
        os.environ["XDG_DATA_HOME"] = os.path.join(self.tmp.name, "xdgdata")
        self.assertIn("file:" + os.path.realpath(os.path.join(data, "other.timer")), self.keys(self.wake()))

    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)
        return os.path.realpath(path)

    def test_symlinked_unit_directory_is_scanned_at_its_target(self):
        # Review round 4 F1: os.walk doesn't follow ~/.config/systemd/user
        # when it is a symlink, e.g. into a dotfiles checkout.
        unit = self.write(os.path.join(self.tmp.name, "dotfiles", "units", "poll.service"),
                          f"[Service]\nExecStart=/usr/bin/gh-watch --thread {THREAD}\n")
        os.makedirs(os.path.join(self.tmp.name, ".config", "systemd"))
        os.symlink(os.path.dirname(unit), os.path.join(self.tmp.name, ".config", "systemd", "user"))
        self.assertEqual(self.keys(self.wake()), ["file:" + unit])

    def test_transient_and_runtime_units_are_scanned(self):
        # `systemd-run --user --on-calendar ...` leaves its timer and
        # service under $XDG_RUNTIME_DIR/systemd/transient.
        t = self.write(os.path.join(self.runtime, "systemd", "transient", "run-r1.service"),
                       f"ExecStart=/usr/bin/curl -d @x http://h/api/hooks/{INBOX}/tok\n")
        u = self.write(os.path.join(self.runtime, "systemd", "user", "x.service"), f"# {THREAD}\n")
        rep = self.wake()
        self.assertEqual(self.keys(rep), sorted(["file:" + t, "file:" + u]))
        self.assertIn("as an inbox URL", next(i.text for i in rep.items if i.key == "file:" + t))

    def test_system_crontabs_and_user_units_are_scanned(self):
        etc = os.path.join(self.tmp.name, "etc")
        crond = self.write(os.path.join(etc, "cron.d", "desk"), f"0 * * * * zops gh-watch --thread {THREAD}\n")
        crontab = self.write(os.path.join(etc, "crontab"), "# nothing\n17 * * * * root run-parts x\n")
        self.write(os.path.join(etc, "systemd", "user", "other.service"), f"# {OTHER_THREAD}\n")
        self.co.SYSTEM_SENDER_ROOTS = (os.path.join(etc, "systemd", "user"), os.path.join(etc, "cron.d"), crontab)
        self.assertEqual(self.keys(self.wake()), ["file:" + crond])
        with open(crontab, "a") as f:
            f.write(f"*/5 * * * * zops cmd-watch --thread {THREAD}\n")
        self.assertEqual(self.keys(self.wake()), sorted(["file:" + crond, "file:" + crontab]))

    def test_at_jobs_naming_the_thread_are_wakeups(self):
        bindir = os.path.join(self.tmp.name, "bin")
        self.write(os.path.join(bindir, "atq"), "#!/bin/sh\necho '7\tThu Dec 10 09:00:00 2026 a zops'\n"
                   "echo '8\tThu Dec 10 10:00:00 2026 a zops'\n")
        self.write(os.path.join(bindir, "at"), "#!/bin/sh\n[ \"$1\" = -c ] || exit 2\n"
                   f"[ \"$2\" = 7 ] && echo 'curl http://h/api/hooks/{INBOX}/SecretAtToken123456'\n"
                   "[ \"$2\" = 8 ] && echo 'echo unrelated'\nexit 0\n")
        os.chmod(os.path.join(bindir, "atq"), 0o755)
        os.chmod(os.path.join(bindir, "at"), 0o755)
        rep = self.wake()
        self.assertEqual(self.keys(rep), ["at:7"])
        self.assertNotIn("SecretAtToken", " ".join(i.text + i.action for i in rep.items))

    def test_helper_state_dir_is_info(self):
        d = os.path.join(self.tmp.name, ".local", "state", "t3-inbox", "gh-watch", THREAD)
        os.makedirs(d)
        rep = self.wake()
        self.assertEqual(self.keys(rep), [])
        self.assertIn("state:" + d, self.keys(rep, "INFO"))

    def test_recent_inbox_senders_are_listed(self):
        now = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
        for who in ("poller", "poller", "Engine"):
            self.sql("insert into scheduled_task_webhook_deliveries values (?,?,?, 'accepted')",
                     INBOX, now, json.dumps({"from": who, "text": "x"}))
        self.sql("insert into scheduled_task_webhook_deliveries values (?,?,?, 'accepted')",
                 INBOX, "2020-01-01T00:00:00Z", json.dumps({"from": "ancient", "text": "x"}))
        self.sql("insert into scheduled_task_webhook_deliveries values (?,?,?, 'accepted')",
                 OTHER_INBOX, now, json.dumps({"from": "elsewhere", "text": "x"}))
        rep = self.wake()
        self.assertEqual(self.keys(rep, "INFO"), ["sender:Engine", "sender:poller"])
        self.assertIn("x2", next(i.text for i in rep.items if i.key == "sender:poller"))

    # --- acks and the verdict

    def test_ack_holds_a_wakeup(self):
        self.sql("insert into scheduled_tasks values ('s1','reminder',1,?,?,'2026-12-11T09:00:00Z',null)",
                 json.dumps({"type": "once"}), THREAD)
        self.assertEqual(self.keys(self.wake(["schedule:s1"])), [])
        self.assertEqual(self.keys(self.wake(["schedule:*"])), [])

    def transcript(self):
        tr = os.path.join(self.tmp.name, ".claude", "projects", "p", SESSION + ".jsonl")
        os.makedirs(os.path.dirname(tr), exist_ok=True)
        with open(tr, "w") as f:
            f.write(json.dumps({"type": "user", "sessionId": SESSION, "cwd": self.tmp.name,
                                "timestamp": "2026-12-05T00:00:00Z",
                                "message": {"role": "user", "content": "hi"}}) + "\n")

    def test_inbox_url_in_a_sender_never_reaches_the_report(self):
        # Review F1 on change 6abbabad: a matching line was echoed, and with
        # it the token of a literal inbox URL.
        token = "SyntheticInboxToken0123456789abcdefXYZ"
        url = f"http://127.0.0.1:3774/api/hooks/{INBOX}/{token}"
        with open(self.cron, "w") as f:
            f.write(f"*/5 * * * * curl -s -X POST {url} -d @/tmp/x\n")
        cfg = os.path.join(self.tmp.name, ".config", "poller")
        os.makedirs(cfg)
        with open(os.path.join(cfg, "env"), "w") as f:
            f.write(f"INBOX_URL={url}\n")
        self.transcript()
        for extra in ([], ["--json"]):
            out = subprocess.run([sys.executable, SCRIPT, "check", "--session", SESSION, *extra],
                                 capture_output=True, text=True, cwd=self.tmp.name, timeout=60)
            self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
            self.assertNotIn(token[:12], out.stdout + out.stderr)
            self.assertIn("as an inbox URL", out.stdout)
            self.assertIn("crontab line 1", out.stdout)
            self.assertIn("poller/env:1", out.stdout)

    def test_wakeup_alone_needs_you_with_exit_2(self):
        self.sql("insert into scheduled_tasks values ('s1','reminder',1,?,?,'2026-12-11T09:00:00Z',null)",
                 json.dumps({"type": "once"}), THREAD)
        self.transcript()
        out = subprocess.run([sys.executable, SCRIPT, "check", "--session", SESSION], capture_output=True, text=True,
                             cwd=self.tmp.name, timeout=60)
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("1 wake-up(s) to decide", out.stdout.splitlines()[0])
        out = subprocess.run([sys.executable, SCRIPT, "check", "--session", SESSION,
                              "--ack", "schedule:s1"], capture_output=True, text=True, cwd=self.tmp.name, timeout=60)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)


if __name__ == "__main__":
    unittest.main()
