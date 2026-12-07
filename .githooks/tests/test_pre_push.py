"""The pre-push hook, end to end: real `git push` runs to a bare repository,
with a fake engine on PATH and a temporary HOME. No network, no live Engine.

Run from the repository root: python3 -B -m unittest discover -s .githooks/tests
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HOOKS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOK = os.path.join(HOOKS, "pre-push")
REPOSITORY = re.search(r'^REPOSITORY = "([^"]+)"$', open(HOOK).read(), re.M).group(1)
TASK = "317c5f90-0365-435e-8edf-7c499dd6be1e"
CHANGE = "6abbabad-5744-4c1b-88ba-729321e69d18"

FAKE_ENGINE = r'''#!/usr/bin/env python3
import json, os, sys
db = json.load(open(os.environ["FAKE_ENGINE_DB"]))
a = sys.argv[1:]
if db.get("down"):
    sys.exit(1)
if a[:2] == ["mr", "show"] and a[2] and db["mr"]["id"].startswith(a[2]):
    print(json.dumps(db["mr"]))
elif a[:2] == ["repo", "show"] and a[2] == db["mr"]["repo"]:
    print(json.dumps({"path": db["repo_path"]}))
else:
    sys.stderr.write("engine: no entry matching\n"); sys.exit(1)
'''


def git(*args, cwd=None, env=None, check=True):
    p = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True)
    if check and p.returncode != 0:
        raise AssertionError(f"git {' '.join(args)}: {p.stderr}")
    return p


class PrePush(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        home = os.path.join(self.tmp, "home")
        os.makedirs(home)
        bindir = os.path.join(self.tmp, "bin")
        os.makedirs(bindir)
        with open(os.path.join(bindir, "engine"), "w") as f:
            f.write(FAKE_ENGINE)
        os.chmod(os.path.join(bindir, "engine"), 0o755)
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("CLAUDE", "CODEX_", "GIT_", "LANDED_"))}
        self.env.update(HOME=home, PATH=bindir + ":" + os.environ["PATH"],
                        GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                        GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t",
                        FAKE_ENGINE_DB=os.path.join(self.tmp, "engine.json"))
        # The shared repository (bare) and an agent's clone with the hook.
        self.remote = os.path.join(self.tmp, "remote.git")
        git("init", "-q", "--bare", "-b", "main", self.remote, env=self.env)
        self.clone = os.path.join(self.tmp, "clone")
        git("init", "-q", "-b", "main", self.clone, env=self.env)
        hooks = os.path.join(self.clone, ".hooks")
        os.makedirs(hooks)
        shutil.copy(HOOK, os.path.join(hooks, "pre-push"))
        git("config", "core.hooksPath", hooks, cwd=self.clone, env=self.env)
        git("remote", "add", "origin", self.remote, cwd=self.clone, env=self.env)
        self.commit("base")
        git("push", "-q", "origin", "main", cwd=self.clone, env=self.env)  # not an agent: passes
        git("checkout", "-q", "-b", "work", cwd=self.clone, env=self.env)
        self.head = self.commit("the reviewed change")
        # The genius's repository, holding the landed dossier on its base.
        self.genius = os.path.join(self.tmp, "genius")
        git("init", "-q", "-b", "master", self.genius, env=self.env)
        self.dossier(self.head)
        self.set_db()

    def commit(self, msg):
        with open(os.path.join(self.clone, "f"), "a") as f:
            f.write(msg + "\n")
        git("add", "f", cwd=self.clone, env=self.env)
        git("commit", "-q", "-m", msg, cwd=self.clone, env=self.env)
        return git("rev-parse", "HEAD", cwd=self.clone, env=self.env).stdout.strip()

    def dossier(self, head, repository=REPOSITORY, branch="master", name=None):
        git("checkout", "-q", "-B", branch, cwd=self.genius, env=self.env)
        d = os.path.join(self.genius, "docs", "reviews", name or f"thing-{TASK[:8]}")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "manifest.json"), "w") as f:
            json.dump({"repository": repository, "head": head}, f)
        git("add", "-A", cwd=self.genius, env=self.env)
        git("commit", "-q", "-m", "dossier", cwd=self.genius, env=self.env)

    def set_db(self, **over):
        db = {"mr": {"id": CHANGE, "task_id": TASK, "repo": "genius", "base": "master", "status": "landed"},
              "repo_path": self.genius}
        db["mr"].update(over.pop("mr", {}))
        db.update(over)
        with open(self.env["FAKE_ENGINE_DB"], "w") as f:
            json.dump(db, f)

    def push(self, *refspec, agent=True, change=CHANGE[:8]):
        env = dict(self.env)
        if agent:
            env["CLAUDECODE"] = "1"
        if change:
            env["LANDED_CHANGE"] = change
        return git("push", "origin", *(refspec or ("work:main",)), cwd=self.clone, env=env, check=False)

    def remote_main(self):
        return git("rev-parse", "main", cwd=self.remote, env=self.env).stdout.strip()

    def assertRefused(self, p, text):
        self.assertNotEqual(p.returncode, 0, p.stderr)
        self.assertIn("refusing a push from an agent session", p.stderr)
        self.assertIn(text, p.stderr)
        self.assertNotEqual(self.remote_main(), self.head)

    def test_reviewed_landed_head_is_pushed(self):
        p = self.push()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.remote_main(), self.head)

    def test_a_push_from_a_linked_worktree_is_checked_like_any_other(self):
        # AGENTS.md has agents push from their worktree. Git then exports
        # GIT_DIR (the worktree's) to the hook, and the dossier lookup in the
        # other repository must not follow it (found on first use, task
        # 5e424826).
        wt = os.path.join(self.tmp, "wt")
        git("worktree", "add", "-q", wt, "work", cwd=self.clone, env=self.env, check=False)
        if not os.path.isdir(wt):  # `work` is checked out in the clone: detach the clone first
            git("checkout", "-q", "--detach", cwd=self.clone, env=self.env)
            git("worktree", "add", "-q", wt, "work", cwd=self.clone, env=self.env)
        env = dict(self.env, CLAUDECODE="1", LANDED_CHANGE=CHANGE[:8])
        p = git("push", "origin", "work:main", cwd=wt, env=env, check=False)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.remote_main(), self.head)

    def test_a_worktree_push_of_an_unreviewed_commit_is_still_refused(self):
        git("checkout", "-q", "--detach", cwd=self.clone, env=self.env)
        wt = os.path.join(self.tmp, "wt")
        git("worktree", "add", "-q", wt, "work", cwd=self.clone, env=self.env)
        with open(os.path.join(wt, "f"), "a") as f:
            f.write("more\n")
        git("commit", "-q", "-am", "unreviewed", cwd=wt, env=self.env)
        env = dict(self.env, CLAUDECODE="1", LANDED_CHANGE=CHANGE[:8])
        self.assertRefused(git("push", "origin", "work:main", cwd=wt, env=env, check=False), "is not the head")

    def test_codex_sessions_are_agents_too(self):
        env = dict(self.env, CODEX_THREAD_ID="x")
        p = git("push", "origin", "work:main", cwd=self.clone, env=env, check=False)
        self.assertRefused(p, "LANDED_CHANGE")

    def test_humans_push_untouched(self):
        p = self.push(agent=False, change=None)
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_without_a_change_it_refuses(self):
        self.assertRefused(self.push(change=None), "LANDED_CHANGE")

    def test_a_change_not_landed_is_refused(self):
        for status in ("approved", "in-review", "landed-unpushed", "abandoned"):
            self.set_db(mr={"status": status})
            self.assertRefused(self.push(), "not landed")

    def test_an_unknown_change_or_engine_down_is_refused(self):
        self.assertRefused(self.push(change="deadbeef"), "no such change")
        self.set_db(down=True)
        self.assertRefused(self.push(), "no such change")

    def test_another_commit_than_the_reviewed_head_is_refused(self):
        self.commit("an unreviewed commit on top")
        self.assertRefused(self.push(), "is not the head")

    def test_a_dossier_for_another_repository_does_not_count(self):
        git("checkout", "-q", "master", cwd=self.genius, env=self.env)
        shutil.rmtree(os.path.join(self.genius, "docs"))
        git("commit", "-q", "-am", "x", cwd=self.genius, env=self.env)
        self.dossier(self.head, repository="yair/other")
        self.assertRefused(self.push(), "names a head")

    def test_a_dossier_only_on_another_branch_does_not_count(self):
        git("checkout", "-q", "master", cwd=self.genius, env=self.env)
        shutil.rmtree(os.path.join(self.genius, "docs"))
        git("commit", "-q", "-am", "x", cwd=self.genius, env=self.env)
        self.dossier(self.head, branch="unlanded")
        self.assertRefused(self.push(), "names a head")

    def test_another_tasks_dossier_does_not_count(self):
        self.set_db(mr={"task_id": "abcdef12-0000-4000-8000-000000000000"})
        self.assertRefused(self.push(), "names a head")

    def test_a_dossier_repository_not_on_this_host_is_refused(self):
        self.set_db(repo_path=os.path.join(self.tmp, "nowhere"))
        self.assertRefused(self.push(), "not on this host")

    def test_only_main_may_be_pushed(self):
        self.assertRefused(self.push("work:other"), "only to main")

    def test_deleting_main_is_refused(self):
        p = self.push(":main")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("deleting main", p.stderr)

    def test_a_non_fast_forward_is_refused(self):
        # main moves on in the meantime; the reviewed head no longer contains it.
        other = os.path.join(self.tmp, "other")
        git("clone", "-q", self.remote, other, env=self.env)
        with open(os.path.join(other, "g"), "w") as f:
            f.write("x\n")
        git("add", "g", cwd=other, env=self.env)
        git("commit", "-q", "-m", "elsewhere", cwd=other, env=self.env)
        git("push", "-q", "origin", "main", cwd=other, env=self.env)
        p = self.push("+work:main")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("not a fast-forward", p.stderr)


if __name__ == "__main__":
    unittest.main()
