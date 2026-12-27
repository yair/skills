"""closeout check: what can still wake a session's T3 thread after it is
settled. Hermetic: a temporary HOME holding a T3 database built here, a fake
engine and a fake crontab on PATH."""

import hashlib
import json
import os
import shlex
import sqlite3
import subprocess
import sys
import time
import unittest
import uuid
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_false_positives import SCRIPT, Base, TASK_DONE, TASK_OPEN, load  # noqa: E402
from test_unit_starters import FAKE_BUSCTL  # noqa: E402

THREAD = "mcp:aaaaaaaa-1111-4222-8333-444444444444"
OTHER_THREAD = "mcp:bbbbbbbb-1111-4222-8333-444444444444"
SESSION = "c0ffee00-1111-4222-8333-444444444444"
# t3-inbox's ids for the two threads' inboxes: uuid5(its namespace, thread).
T3_INBOX_NAMESPACE = uuid.UUID("7b1def85-152e-512f-a5d6-68a161433cd5")
INBOX = str(uuid.uuid5(T3_INBOX_NAMESPACE, THREAD))
OTHER_INBOX = str(uuid.uuid5(T3_INBOX_NAMESPACE, OTHER_THREAD))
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
        # Nothing of the host's: no system roots, an empty `at` queue. The
        # CLI tests' checker inherits all of this.
        os.environ["CLOSEOUT_SYSTEM_SENDER_ROOTS"] = ""
        self.unit_paths = os.path.join(self.tmp.name, "unit-paths")
        open(self.unit_paths, "w").close()
        os.environ["FAKE_UNIT_PATHS"] = self.unit_paths
        # The running manager's load path (systemctl --user show -p UnitPath):
        # none unless a test writes one.
        self.manager_paths = os.path.join(self.tmp.name, "manager-paths")
        os.environ["FAKE_MANAGER_PATHS"] = self.manager_paths
        for name, body in (("atq", "#!/bin/sh\nexit 0\n"), ("at", "#!/bin/sh\nexit 1\n"),
                           ("busctl", FAKE_BUSCTL),
                           ("systemd-analyze", '#!/bin/sh\n[ "$1 $2" = "--user unit-paths" ] || exit 2\n'
                                               'cat "$FAKE_UNIT_PATHS"\n')):
            with open(os.path.join(bindir, name), "w") as f:
                f.write(body)
            os.chmod(os.path.join(bindir, name), 0o755)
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

    def test_follow_of_a_finished_task_is_unfollowed_without_asking(self):
        def follow(task):
            return {"task": task, "inbox": INBOX, "actor": "claude", "events": ["comment", "done"]}
        for status in ("done", "abandoned"):
            with self.subTest(status=status):
                self.set_db(tasks=[{"id": TASK_DONE, "title": "finished work", "status": status},
                                   {"id": TASK_OPEN, "title": "open work", "status": "in-progress"}],
                            mrs=[], follows=[follow(TASK_DONE), follow(TASK_OPEN)])
                rep = self.wake()
                self.assertEqual(self.keys(rep), ["follow:" + TASK_OPEN])
                self.assertEqual(self.keys(rep, "AUTO"), ["follow:" + TASK_DONE])
                item = next(i for i in rep.items if i.level == "AUTO")
                self.assertIn("finished work", item.text)
                self.assertEqual(item.action, f"engine task unfollow {TASK_DONE[:8]} --by claude --inbox {INBOX}")

    def test_unfollow_command_quotes_the_holder(self):
        # Review round 1 F1: the session runs this command as printed.
        for status, level in (("done", "AUTO"), ("in-progress", "WAKE")):
            with self.subTest(status=status):
                self.set_db(tasks=[{"id": TASK_DONE, "title": "work", "status": status}], mrs=[], follows=[
                    {"task": TASK_DONE, "inbox": INBOX, "actor": "QA Lead", "events": ["comment"]}])
                action = next(i for i in self.wake().items if i.level == level).action
                command = action[action.index("engine task unfollow"):].rstrip(")")
                self.assertEqual(shlex.split(command), ["engine", "task", "unfollow", TASK_DONE[:8],
                                                        "--by", "QA Lead", "--inbox", INBOX])

    def test_follow_of_a_task_that_cannot_be_read_is_a_question(self):
        self.set_db(tasks=[], mrs=[], follows=[
            {"task": TASK_DONE, "inbox": INBOX, "actor": "claude", "events": ["comment"]}])
        rep = self.wake()
        self.assertEqual((self.keys(rep), self.keys(rep, "AUTO")), (["follow:" + TASK_DONE], []))

    def test_failed_follow_listing_is_said(self):
        self.set_db(tasks=[], mrs=[], follows_fail=True)
        rep = self.wake()
        self.assertEqual(self.keys(rep), ["unchecked:follows"])  # the gate fails closed
        self.assertNotIn("OK", [i.level for i in rep.items])  # and no line beside it says all is well
        self.assertEqual(self.keys(self.wake(["unchecked:follows"])), [])

    def test_follow_on_the_threads_fixed_inbox_id_counts_without_its_task(self):
        # The hook recreates the inbox under the same id on the next prompt.
        self.sql("delete from scheduled_tasks where task_id = ?", INBOX)
        self.set_db(tasks=[{"id": TASK_OPEN, "title": "open work", "status": "in-progress"}], mrs=[], follows=[
            {"task": TASK_OPEN, "inbox": INBOX, "actor": "claude", "events": ["landed"]}])
        self.assertEqual(self.keys(self.wake()), ["follow:" + TASK_OPEN])

    def test_renamed_inbox_is_still_the_inbox(self):
        self.sql("update scheduled_tasks set title = 'my inbox' where task_id = ?", INBOX)
        self.assertEqual(self.keys(self.wake()), [])

    def test_another_webhook_titled_inbox_is_a_wakeup(self):
        # Review round 6 F1: only the fixed id makes a webhook the inbox.
        self.sql("insert into scheduled_tasks values ('impostor','Inbox',1,?,?,null,null)", WEBHOOK, THREAD)
        self.assertEqual(self.keys(self.wake()), ["schedule:impostor"])

    def test_unreadable_sources_fail_closed(self):
        self.sql("drop table scheduled_tasks")
        self.assertIn("unchecked:schedules", self.keys(self.wake()))

    def test_unfinished_file_scan_fails_closed(self):
        self.write(os.path.join(self.tmp.name, ".config", "a"), "nothing\n")
        self.assertEqual(self.co.files_naming({THREAD: "x"}, budget=-1)[-1][0], "scan")
        self.co.files_naming = lambda needles: [("scan", "", "~/.config scan stopped after 3s")]
        self.assertEqual(self.keys(self.wake()), ["unchecked:files"])

    def test_no_crontab_is_no_question_but_a_failing_one_is(self):
        self.assertEqual(self.keys(self.wake()), [])  # the fake says "no crontab for ..."
        self.write(os.path.join(self.tmp.name, "bin", "crontab"), "#!/bin/sh\necho 'cannot open' >&2\nexit 1\n")
        self.assertEqual(self.keys(self.wake()), ["unchecked:crontab"])

    def test_failing_at_queue_fails_closed(self):
        self.write(os.path.join(self.tmp.name, "bin", "atq"), "#!/bin/sh\necho 'atd down' >&2\nexit 1\n")
        self.assertEqual(self.keys(self.wake()), ["unchecked:at"])

    @unittest.skipIf(os.geteuid() == 0, "root reads every file")
    def test_unreadable_files_are_counted(self):
        path = self.write(os.path.join(self.tmp.name, ".config", "secret"), "x\n")
        os.chmod(path, 0)
        rep = self.wake()
        self.assertEqual(self.keys(rep), [])
        self.assertIn("1 file(s)", next(i.text for i in rep.items if i.key == "unreadable"))

    def test_missing_optional_tables_are_no_question(self):
        self.sql("drop table workflow_runs")
        self.sql("drop table orchestration_v2_projection_subagents")
        self.assertEqual(self.keys(self.wake()), [])

    # --- delegated work and workflows

    def test_running_delegate_and_workflow_are_wakeups(self):
        self.sql("insert into orchestration_v2_projection_subagents values ('n1',?,'child-1','running','t3',null)",
                 THREAD)
        self.sql("insert into orchestration_v2_projection_subagents values ('n2',?,'child-2','completed','t3',"
                 "'2026-12-01')", THREAD)
        self.sql("insert into workflow_runs values ('w1','review','review changes','waiting',null,?,null,null)",
                 json.dumps({"threadId": THREAD}))
        self.sql("insert into workflow_runs values ('w2','review','old','done','2026-12-01',?,null,null)",
                 json.dumps({"threadId": THREAD}))
        rep = self.wake()
        self.assertEqual(self.keys(rep), ["delegate:child-1", "workflow:w1"])
        workflow = next(i for i in rep.items if i.key == "workflow:w1")
        self.assertIn("review changes", workflow.text)
        self.assertNotIn("PR watch", workflow.text)
        self.assertNotIn("unwatch_pull_request", workflow.action)

    # --- PR watches: settling the thread ends them, so they are a question too

    def set_pull_requests(self, links):
        self.sql("update orchestration_v2_projection_threads set payload_json=? where thread_id=?",
                 json.dumps({"settledOverride": None, "pullRequests": links}), THREAD)

    def test_pr_watch_is_a_wakeup_that_settling_ends(self):
        watch = {"until": "checks", "since": "2026-12-07T10:00:00.000Z"}
        self.set_pull_requests([
            {"host": "github.com", "repository": "yair/skills", "number": 12,
             "url": "https://github.com/yair/skills/pull/12", "source": "agent", "watch": watch},
            {"host": "github.com", "repository": "yair/skills", "number": 13,
             "url": "https://github.com/yair/skills/pull/13", "source": "agent"},  # linked, not watched
            {"host": "github.com", "repository": "yair/skills", "number": 14,
             "url": "https://github.com/yair/skills/pull/14", "source": "agent", "watch": None},
            {"host": "github.com", "repository": "yair/skills", "number": 15,
             "url": "https://github.com/yair/skills/pull/15", "source": "stack-dismissed", "watch": watch},
            "not a link", 7, None])
        rep = self.wake()
        self.assertEqual(self.keys(rep), ["prwatch:yair/skills#12"])
        item = next(i for i in rep.items if i.key == "prwatch:yair/skills#12")
        self.assertIn("yair/skills#12", item.text)
        self.assertIn("settling (or archiving) the thread ends it", item.text)
        self.assertIn("unwatch_pull_request", item.action)
        self.assertIn("let settling end it", item.action)
        self.assertEqual(self.keys(self.wake(["prwatch:yair/skills#12"])), [])
        self.assertEqual(self.keys(self.wake(["prwatch:*"])), [])

    def test_watch_on_another_thread_is_not_this_ones(self):
        self.sql("update orchestration_v2_projection_threads set payload_json=? where thread_id=?",
                 json.dumps({"pullRequests": [{"repository": "yair/skills", "number": 12, "watch": {}}]}),
                 OTHER_THREAD)
        self.assertEqual(self.keys(self.wake()), [])

    def test_odd_pr_link_fields_get_a_stable_digest_key(self):
        odd = {"host": ["x"], "repository": "yair/skills; rm -rf ~", "number": "12\nINJECTED",
               "url": {"a": 1}, "watch": {"until": "checks"}}
        self.set_pull_requests([odd, {"repository": "yair/skills", "number": True, "watch": {}}])
        rep = self.wake()
        keys = self.keys(rep)
        self.assertEqual(len(keys), 2)
        for key in keys:
            self.assertRegex(key, r"^prwatch:[0-9a-f]{12}$")
        self.assertEqual(keys, self.keys(self.wake()))  # stable across runs
        for item in rep.items:
            self.assertNotIn("\n", item.text)

    def test_unreadable_pull_requests_fail_closed(self):
        self.set_pull_requests({"not": "a list"})
        self.assertEqual(self.keys(self.wake()), ["unchecked:prwatches"])
        self.assertEqual(self.keys(self.wake(["unchecked:prwatches"])), [])

    def test_thread_row_that_is_not_json_fails_closed(self):
        # Through the normal path: the provider row still maps the session
        # to its thread, so the checks run and fail closed on the payload.
        for bad in ("{oops", "[1, 2]", "null", "", None, b"\xff\xfe{}"):  # the last: a BLOB that isn't UTF-8
            self.sql("update orchestration_v2_projection_threads set payload_json=? where thread_id=?", bad, THREAD)
            self.assertEqual(self.co.t3_threads()[SESSION]["thread"], THREAD, bad)
            self.assertEqual(self.keys(self.wake()), ["unchecked:prwatches"], bad)

    def test_unreadable_schedule_counts_as_a_wakeup(self):
        for n, bad in enumerate((b"\xff\xfe{}", "[1]", "{oops")):
            self.sql("insert into scheduled_tasks values (?,?,1,?,?,null,null)", f"odd-{n}", "odd", bad, THREAD)
        self.assertEqual(self.keys(self.wake()), ["schedule:odd-0", "schedule:odd-1", "schedule:odd-2"])

    def test_text_that_is_not_utf8_fails_closed_per_row(self):
        # Round 19: invalid UTF-8 stored as TEXT (not a BLOB) made the driver
        # raise inside fetchall(), losing the whole query.
        self.sql("update orchestration_v2_projection_threads set payload_json=CAST(X'FF7B7D' AS TEXT) "
                 "where thread_id=?", THREAD)
        self.assertEqual(self.co.t3_threads()[SESSION]["thread"], THREAD)
        self.sql("insert into scheduled_tasks values ('odd-text','odd',1,CAST(X'FF7B7D' AS TEXT),?,null,null)",
                 THREAD)
        self.sql("insert into orchestration_v2_projection_subagents values "
                 "('n9',?,'child-9',CAST(X'FF' AS TEXT),'t3',null)", THREAD)
        self.assertEqual(self.keys(self.wake()), ["delegate:child-9", "schedule:odd-text", "unchecked:prwatches"])
        self.sql("update orchestration_v2_projection_provider_threads set payload_json=CAST(X'FF7B7D' AS TEXT) "
                 "where thread_id=?", THREAD)
        self.assertNotIn(SESSION, self.co.t3_threads())  # the mapping itself is unreadable: no crash

    def test_odd_provider_rows_are_skipped_without_crashing(self):
        for bad in ("{oops", "[1]", b"\xff\xfe{}", json.dumps({"nativeThreadRef": "x"}),
                    json.dumps({"nativeThreadRef": {"nativeId": ["not", "a", "string"]}})):
            self.sql("update orchestration_v2_projection_provider_threads set payload_json=? where thread_id=?",
                     bad, THREAD)
            self.assertNotIn(SESSION, self.co.t3_threads(), bad)

    def test_ack_of_one_pr_watch_never_covers_another(self):
        self.set_pull_requests([{"repository": "yair/skills", "number": n, "watch": {}} for n in (12, 123)]
                               + [{"repository": "yair/skills-extra", "number": 12, "watch": {}}])
        both = ["prwatch:yair/skills#12", "prwatch:yair/skills#123", "prwatch:yair/skills-extra#12"]
        self.assertEqual(self.keys(self.wake()), both)
        self.assertEqual(self.keys(self.wake(["prwatch:yair/skills#12"])),
                         ["prwatch:yair/skills#123", "prwatch:yair/skills-extra#12"])
        self.assertEqual(self.keys(self.wake(["prwatch:yair/skills"])), both)  # a bare prefix acks nothing
        self.assertEqual(self.keys(self.wake(["prwatch:yair/skills#*"])), ["prwatch:yair/skills-extra#12"])
        # Other kinds keep their prefix acks.
        self.assertTrue(self.co.ack_matches("follow:317c5f90-aaaa", "follow:317c5f90"))

    def test_thread_table_unreadable_fails_closed(self):
        con = sqlite3.connect(":memory:")
        rep = self.co.Report([])
        self.assertEqual(self.co.pr_watches(rep, con, THREAD), 0)
        con.close()
        self.assertEqual(self.keys(rep), ["unchecked:prwatches"])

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
        self.assertEqual(self.keys(rep), [self.ckey(2), self.fkey(os.path.realpath(os.path.join(cfg, "thread-id")), 1)])

    def test_browser_data_is_searched_at_its_top_level_only(self):
        # b454b368: a browser with this thread's T3 page open stores its id.
        browser = os.path.join(self.tmp.name, ".config", "vivaldi")
        self.write(os.path.join(browser, "Local State"), "{}\n")
        self.write(os.path.join(browser, "Default", "Local Storage", "leveldb", "1.log"), f"\0{THREAD}\0\n")
        self.write(os.path.join(browser, "Default", "Sessions", "Tabs_1"), f"\0{THREAD}\0\n")
        rep = self.wake()
        self.assertEqual(self.keys(rep), [])
        self.assertEqual([i.text for i in rep.items if i.key == "browsers"],
                         ["browser and Electron app data not searched below the top level: ~/.config/vivaldi"])
        # An Electron app's own settings, and everything beside it, still count.
        settings = self.write(os.path.join(browser, "config.json"), f'{{"hook": "{INBOX}"}}\n')
        other = self.write(os.path.join(self.tmp.name, ".config", "desk", "sub", "id"), THREAD + "\n")
        self.assertEqual(self.keys(self.wake()), sorted([self.fkey(settings, 1), self.fkey(other, 1)]))

    def test_skipped_browser_data_is_named_when_the_scan_runs_out_of_time(self):
        browser = os.path.join(self.tmp.name, ".config", "vivaldi")
        self.write(os.path.join(browser, "Local State"), "{}\n")
        self.write(os.path.join(browser, "Default", "id"), THREAD + "\n")
        late, clock, real_short = [], time.time, self.co.short

        def short(path):  # time runs out as the browser is met
            late.extend([1] if path == browser else [])
            return real_short(path)
        with mock.patch.object(self.co, "short", short), \
                mock.patch.object(self.co.time, "time", lambda: clock() + 1000 * len(late)):
            hits = self.co.files_naming({THREAD: "thread id"})
        self.assertIn(("browsers", "", "browser and Electron app data not searched below the top level: "
                       "~/.config/vivaldi"), hits)
        self.assertEqual([h[0] for h in hits if "scan stopped" in h[2]], ["scan"])

    def test_skipped_browser_data_is_named_in_full(self):
        xdg = os.path.join(self.tmp.name, "x" * 90)
        for name in ("chromium", "vivaldi"):
            self.write(os.path.join(xdg, name, "Local State"), "{}\n")
            self.write(os.path.join(xdg, name, "Default", "id"), THREAD + "\n")
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": xdg}):
            rep = self.wake()
        self.assertEqual([i.text for i in rep.items if i.key == "browsers"],
                         ["browser and Electron app data not searched below the top level: "
                          f"~/{'x' * 90}/chromium, ~/{'x' * 90}/vivaldi"])

    def test_the_marker_never_hides_a_whole_root(self):
        config = os.path.join(self.tmp.name, ".config")
        self.write(os.path.join(config, "Local State"), "{}\n")
        desk = self.write(os.path.join(config, "desk", "id"), THREAD + "\n")
        rep = self.wake()
        self.assertEqual(self.keys(rep), [self.fkey(desk, 1)])
        self.assertEqual([i for i in rep.items if i.key == "browsers"], [])

    def test_manager_only_unit_directory_is_scanned(self):
        # unit-starters round 27, applied to the file scan: the running
        # manager may load from a directory the analyzer doesn't list.
        units = os.path.join(self.tmp.name, "manager only")  # a space in it
        os.makedirs(units)
        unit = os.path.join(units, "poll.service")
        with open(unit, "w") as f:
            f.write(f"[Service]\nExecStart=/usr/bin/gh-watch --thread {THREAD}\n")
        with open(self.manager_paths, "w") as f:
            f.write(units + "\n")
        self.assertEqual(self.keys(self.wake()), [self.fkey(os.path.realpath(unit), 2)])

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
                         [self.fkey(os.path.realpath(unit), 2),
                          self.fkey(os.path.realpath(os.path.join(xdg, "thread-id")), 1)])
        data = os.path.join(self.tmp.name, "xdgdata", "systemd", "user")
        os.makedirs(data)
        with open(os.path.join(data, "other.timer"), "w") as f:
            f.write(f"[Service]\nExecStart=/usr/bin/true {INBOX}\n")
        os.environ["XDG_DATA_HOME"] = os.path.join(self.tmp.name, "xdgdata")
        self.assertIn(self.fkey(os.path.realpath(os.path.join(data, "other.timer")), 2), self.keys(self.wake()))

    def fkey(self, path, n):
        """The checker's key for line N of a scanned file."""
        with open(path, "rb") as f:
            return self.co.job_keys("file:" + path, f.read().splitlines())[n - 1]

    def ckey(self, n):
        with open(self.cron, "rb") as f:
            return self.co.job_keys("crontab", f.read().splitlines())[n - 1]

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
        self.assertEqual(self.keys(self.wake()), [self.fkey(unit, 2)])

    def test_unit_directory_resolving_into_a_pruned_config_subtree_is_scanned(self):
        # Review round 5 F1: the target sits in a dot-directory of
        # ~/.config, which the config walk skips.
        unit = self.write(os.path.join(self.tmp.name, ".config", ".dotfiles", "units", "poll.service"),
                          f"ExecStart=/usr/bin/gh-watch --thread {THREAD}\n")
        os.makedirs(os.path.join(self.tmp.name, ".config", "systemd"))
        os.symlink(os.path.dirname(unit), os.path.join(self.tmp.name, ".config", "systemd", "user"))
        self.assertEqual(self.keys(self.wake()), [self.fkey(unit, 1)])

    def test_a_file_reached_twice_is_reported_once(self):
        unit = self.write(os.path.join(self.tmp.name, ".config", "systemd", "user", "poll.service"),
                          f"ExecStart=/usr/bin/gh-watch --thread {THREAD}\n")
        self.assertEqual(self.keys(self.wake()), [self.fkey(unit, 1)])

    def test_systemds_own_unit_paths_are_scanned(self):
        # Review round 7 F1: e.g. /usr/local/lib/systemd/user, which only
        # systemd's list names.
        lib = os.path.join(self.tmp.name, "usr", "local", "lib", "systemd", "user")
        unit = self.write(os.path.join(lib, "desk-poll.service"), f"ExecStart=/usr/bin/gh-watch --thread {THREAD}\n")
        self.assertEqual(self.keys(self.wake()), [])
        with open(self.unit_paths, "w") as f:
            f.write(lib + "\n" + os.path.join(self.tmp.name, "missing") + "\n")
        self.assertEqual(self.keys(self.wake()), [self.fkey(unit, 1)])

    def test_transient_and_runtime_units_are_scanned(self):
        # `systemd-run --user --on-calendar ...` leaves its timer and
        # service under $XDG_RUNTIME_DIR/systemd/transient.
        t = self.write(os.path.join(self.runtime, "systemd", "transient", "run-r1.service"),
                       f"ExecStart=/usr/bin/curl -d @x http://h/api/hooks/{INBOX}/tok\n")
        u = self.write(os.path.join(self.runtime, "systemd", "user", "x.service"),
                       f"ExecStart=/usr/bin/true {THREAD}\n")
        rep = self.wake()
        self.assertEqual(self.keys(rep), sorted([self.fkey(t, 1), self.fkey(u, 1)]))
        self.assertIn("as an inbox URL", next(i.text for i in rep.items if i.key == self.fkey(t, 1)))

    def test_system_crontabs_and_user_units_are_scanned(self):
        etc = os.path.join(self.tmp.name, "etc")
        crond = self.write(os.path.join(etc, "cron.d", "desk"), f"0 * * * * zops gh-watch --thread {THREAD}\n")
        crontab = self.write(os.path.join(etc, "crontab"), "# nothing\n17 * * * * root run-parts x\n")
        self.write(os.path.join(etc, "systemd", "user", "other.service"), f"ExecStart=/usr/bin/true {OTHER_THREAD}\n")
        os.environ["CLOSEOUT_SYSTEM_SENDER_ROOTS"] = ":".join(
            (os.path.join(etc, "systemd", "user"), os.path.join(etc, "cron.d"), crontab))
        self.assertEqual(self.keys(self.wake()), [self.fkey(crond, 1)])
        with open(crontab, "a") as f:
            f.write(f"*/5 * * * * zops cmd-watch --thread {THREAD}\n")
        self.assertEqual(self.keys(self.wake()), sorted([self.fkey(crond, 1), self.fkey(crontab, 3)]))

    def test_each_matching_line_of_a_file_is_its_own_question(self):
        # Review round 8 F1: two jobs in one cron.d file are two decisions.
        etc = os.path.join(self.tmp.name, "etc")
        crond = self.write(os.path.join(etc, "cron.d", "desk"),
                           f"0 * * * * zops gh-watch --thread {THREAD}\nMAILTO=x\n"
                           f"30 * * * * zops cmd-watch --thread {THREAD} --name v\n")
        os.environ["CLOSEOUT_SYSTEM_SENDER_ROOTS"] = os.path.join(etc, "cron.d")
        self.assertEqual(self.keys(self.wake()), sorted([self.fkey(crond, 1), self.fkey(crond, 3)]))
        self.assertEqual(self.keys(self.wake([self.fkey(crond, 1)])), [self.fkey(crond, 3)])

    def test_a_kept_job_stays_acked_when_another_is_removed(self):
        # Review round 9 F1: keys follow the job, not its line number.
        stop = f"*/5 * * * * gh-watch --thread {THREAD}"
        keep = f"0 1 * * * cmd-watch --thread {THREAD} --name v"
        with open(self.cron, "w") as f:
            f.write(f"{stop}\nMAILTO=x\n{keep}\n")
        # Its environment (MAILTO=x above it) and the line.
        kept = "crontab:" + hashlib.sha256(b"MAILTO=x\n" + keep.encode()).hexdigest()[:12]
        self.assertEqual(self.keys(self.wake()), sorted([self.ckey(1), kept]))
        self.assertEqual(self.keys(self.wake([kept])), [self.ckey(1)])
        with open(self.cron, "w") as f:  # the user stopped the first job
            f.write(f"MAILTO=x\n{keep}\n")
        self.assertEqual(self.keys(self.wake([kept])), [])
        self.assertNotIn(THREAD, kept)

    def test_the_same_line_under_two_environments_is_two_jobs(self):
        # Review round 10 F1: an assignment above a job changes what it does.
        job = f"*/5 * * * * gh-watch --thread {THREAD}"
        with open(self.cron, "w") as f:
            f.write(f"MODE=a\n{job}\nMODE=b\n{job}\n{job}\n")
        rep = self.wake()
        self.assertEqual(self.keys(rep), sorted([self.ckey(2), self.ckey(4)]))
        # Lines 4 and 5 are byte-identical copies under MODE=b: one job, one
        # decision, and the item says there are two.
        self.assertEqual(self.ckey(4), self.ckey(5))
        self.assertIn("2 identical copies", next(i.text for i in rep.items if i.key == self.ckey(4)))

    def test_keeping_one_of_two_identical_copies_keeps_its_ack(self):
        # Review round 11 F1: copies share a key, so whichever one survives,
        # the user's ack still holds it on the rerun.
        job = f"*/5 * * * * gh-watch --thread {THREAD}"
        with open(self.cron, "w") as f:
            f.write(f"{job}\n{job}\n")
        kept = self.ckey(2)
        self.assertEqual(self.keys(self.wake([kept])), [])
        with open(self.cron, "w") as f:  # the user stopped the first copy
            f.write(f"{job}\n")
        self.assertEqual(self.keys(self.wake([kept])), [])
        self.assertEqual(self.keys(self.wake()), [kept])

    def test_two_failing_sources_are_two_questions(self):
        # Review round 10 F2: acking one source error must not clear another.
        self.write(os.path.join(self.tmp.name, "bin", "crontab"), "#!/bin/sh\necho 'cannot open' >&2\nexit 1\n")
        self.write(os.path.join(self.tmp.name, "bin", "atq"), "#!/bin/sh\necho 'atd down' >&2\nexit 1\n")
        self.assertEqual(self.keys(self.wake()), ["unchecked:at", "unchecked:crontab"])
        self.assertEqual(self.keys(self.wake(["unchecked:crontab"])), ["unchecked:at"])

    def test_commented_out_jobs_are_no_question(self):
        # Review round 13 F1: a commented-out entry doesn't run, in a system
        # crontab as in the user's; `;` is a comment in a unit file too.
        etc = os.path.join(self.tmp.name, "etc")
        crond = self.write(os.path.join(etc, "cron.d", "desk"),
                           f"# 0 * * * * zops gh-watch --thread {THREAD}\n"
                           f"  #30 * * * * zops gh-watch --thread {THREAD}\n"
                           f"15 * * * * zops cmd-watch --thread {THREAD} --name v\n")
        unit = self.write(os.path.join(etc, "user", "a.service"),
                          f"; ExecStart=/usr/bin/gh-watch --thread {THREAD}\n# {INBOX}\n")
        os.environ["CLOSEOUT_SYSTEM_SENDER_ROOTS"] = os.path.join(etc, "cron.d") + ":" + os.path.dirname(unit)
        self.assertEqual(self.keys(self.wake()), [self.fkey(crond, 3)])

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
        self.assertEqual(self.keys(rep), ["at:0000000007"])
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

    def test_odd_sender_bodies_never_break_the_check(self):
        # Review round 12 F1: `from` is the sender's choice, any JSON type.
        now = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
        for body in (json.dumps({"from": {"x": 1}, "text": "t"}), json.dumps({"from": ["a"], "text": "t"}),
                     json.dumps({"from": 7, "text": "t"}), json.dumps({"from": "  ", "text": "t"}),
                     json.dumps(["a", "b"]), "not json", None):
            self.sql("insert into scheduled_task_webhook_deliveries values (?,?,?, 'accepted')", INBOX, now, body)
        rep = self.wake()
        self.assertEqual(self.keys(rep), [])
        self.assertEqual(self.keys(rep, "INFO"), ["sender:(no from)", "sender:(unreadable body)"])
        self.sql("insert into scheduled_tasks values ('s1','reminder',1,?,?,'2026-12-11T09:00:00Z',null)",
                 json.dumps({"type": "once"}), THREAD)
        self.transcript()
        out = subprocess.run([sys.executable, SCRIPT, "check", "--session", SESSION, "--json"],
                             capture_output=True, text=True, cwd=self.tmp.name, timeout=60)
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertEqual(json.loads(out.stdout)["exit"], 2)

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
            self.assertIn("crontab line 1 names", out.stdout)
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
