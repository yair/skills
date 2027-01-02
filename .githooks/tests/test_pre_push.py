"""The pre-push hook, end to end: real `git push` runs to a bare repository
with a temporary HOME. No network.

Run from the repository root: python3 -B -m unittest discover -s .githooks/tests
"""
import os
import shutil
import subprocess
import tempfile
import unittest

HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "pre-push")
AGENTS = ({"CLAUDECODE": "1"}, {"CODEX_THREAD_ID": "t"}, {"CODEX_CI": "1"})


class PrePush(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "CODEX_", "GIT_"))}
        self.env.update(HOME=self.tmp, GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                        GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        self.remote, self.clone = os.path.join(self.tmp, "remote.git"), os.path.join(self.tmp, "clone")
        hooks = os.path.join(self.tmp, "hooks")
        os.makedirs(hooks)
        shutil.copy(HOOK, hooks)
        self.git("init", "-q", "--bare", "-b", "main", self.remote, cwd=self.tmp)
        self.git("init", "-q", "-b", "main", self.clone, cwd=self.tmp)
        self.git("config", "core.hooksPath", hooks)
        self.git("remote", "add", "origin", self.remote)
        self.git("commit", "-q", "--allow-empty", "-m", "base")
        self.git("push", "-q", "origin", "main")
        self.git("checkout", "-q", "-b", "work")
        self.git("commit", "-q", "--allow-empty", "-m", "change")

    def git(self, *args, cwd=None, env=None, check=True):
        return subprocess.run(["git", *args], cwd=cwd or self.clone, env={**self.env, **(env or {})},
                              capture_output=True, text=True, check=check)

    def main(self):
        return self.git("rev-parse", "main", cwd=self.remote).stdout

    def test_an_agent_cannot_push(self):
        before = self.main()
        for agent in AGENTS:
            for ref in ("work:main", "work:work", ":main"):
                done = self.git("push", "origin", ref, env={**agent, "LANDED_CHANGE": "6abbabad"}, check=False)
                self.assertNotEqual(done.returncode, 0, (agent, ref))
                self.assertIn("give Yair the push command", done.stderr)
        self.assertEqual(self.main(), before)
        self.assertEqual(self.git("branch", "--list", "work", cwd=self.remote).stdout, "")

    def test_an_agent_cannot_push_from_a_linked_worktree(self):
        tree = os.path.join(self.tmp, "tree")
        self.git("checkout", "-q", "main")
        self.git("worktree", "add", "-q", tree, "work")
        self.assertNotEqual(self.git("push", "origin", "work:main", cwd=tree, env=AGENTS[0], check=False).returncode, 0)

    def test_yairs_push_passes(self):
        self.git("push", "-q", "origin", "work:main")
        self.assertEqual(self.main(), self.git("rev-parse", "work").stdout)

    def test_yair_pushes_a_branch_fetched_from_another_host(self):
        """The command AGENTS.md gives for a branch on a host without Yair's key."""
        other = os.path.join(self.tmp, "other")
        self.git("clone", "-q", self.remote, other, cwd=self.tmp)
        self.git("config", "core.hooksPath", os.path.join(self.tmp, "hooks"), cwd=other)
        self.git("fetch", "-q", self.clone, "work", cwd=other)
        self.git("push", "-q", "origin", "FETCH_HEAD:main", cwd=other)
        self.assertEqual(self.main(), self.git("rev-parse", "work").stdout)


if __name__ == "__main__":
    unittest.main()
