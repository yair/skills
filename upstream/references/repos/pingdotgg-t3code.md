# Profile: pingdotgg/t3code (T3 Code)

T3 Code is Yair's main agent interface, so its bugs are worth fixing upstream.
Upstream accepts few outside PRs and triages them strictly. A PR that breaks
their rules is closed, however good the code. This profile is the route that
produced PR #20861 (issue #10553), and covers the mistakes made along the way.
It was the `t3code-upstream` skill until 2026-12-18.

Read [`pingdotgg-t3code-rules.md`](pingdotgg-t3code-rules.md) first, and run
the diff command at its top: upstream rules change between releases. Not for
running or configuring T3 on our machines; for that, see docs/t3code.md in the
zhizi repo.

## Where things are

| | |
|---|---|
| Checkout | `~/w/t3code`. `origin` = pingdotgg/t3code (partial clone); `fork` = yair/t3code. Between pieces of work it is kept without `node_modules` (about 5 GB) and without extra worktrees; `pnpm install` brings it back |
| Pushing | `git push fork <branch>` only. Never push to `origin` |
| Branch | `fix/<slug>` from fresh `origin/main` |
| PR body draft | `~/w/t3code/.git/PR_BODY_<issue>.md`. Keep it there, edit it, `gh pr edit --body-file` |
| Evidence | orphan branch `evidence/pr-<issue>-<slug>` on the fork; embed via `https://raw.githubusercontent.com/yair/t3code/<sha>/<file>.png`, pinned to the commit SHA |
| Scripts | `S=~/w/skills/upstream/scripts/t3code`: `$S/t3dev`, `$S/shot.mjs`, `$S/beforeafter`, `$S/lintdiff`. Call them by that absolute path; they are not in the checkout |
| Live T3 | the `t3code.service` user unit on zhizi, version under `~/.t3/runtime/versions/`. Don't touch it |
| Engine | genius `zhizi-admin`; one task per upstream PR |

## 1. Problem first

- It must be triaged: the `via-triage` label plus a maintainer's triage
  comment. Save that comment's URL for Scope and approval. If there's no
  issue, write one first, with a minimal repro using made-up paths.
- If the triage suggested an approach you're not taking, you need a reason
  you can state in one paragraph.
- Yair's install trails main. Compare `git tag --contains <sha>` with the
  version under `~/.t3/runtime/versions/`.
- Main moves faster than a PR. Before building, and again before rebasing
  a stale PR, check what current main actually does with the failing input,
  with a real-data replay (in §2) if real threads are involved. Maintainers
  closed #10553 with four click-time PRs in four days. After that, a replay
  of Yair's history found almost no real case left for our evidence
  matcher, and the work was dropped (brain ef417400).

## 2. Fix

Branch from fresh `origin/main` and run `pnpm install`. Follow the
surrounding code, and the rules digest for React Compiler, comments and
`components/ui`. Upstream lands hundreds of commits a day, and `ChatView.tsx`
and `ChatMarkdown.tsx` churn constantly, so keep your footprint there small.
Put logic in `packages/shared` and keep a thin wiring layer in web and mobile.
A context the timeline's rows read is provided per row inside
`MessagesTimeline`, next to `TimelineRowCtx`, never around the list: the
comment there explains why, and #20861 first got this wrong.
A change that affects both web and mobile needs both, or the PR has to say
why one is out of scope.

### Focused checks

Run them in this order, and don't repeat a passing check until the code changes:

```bash
cd ~/w/t3code
npx vp test run <your test files> <neighbouring suites> apps/web/src/reactCompilerCoverage.test.ts
for p in apps/web apps/mobile packages/shared; do (cd $p && pnpm run typecheck); done   # only the packages you touched
npx vp fmt --check <touched files>
$S/lintdiff        # commit first: it refuses while touched files have uncommitted changes
```

Lint: what matters is no *new* diagnostics, because main already has many.
`lintdiff` lints the changed files at the branch and at the merge base,
compares rule and message per file (line moves don't count), and requires new
files to be clean. It exits 1 when the branch adds anything or lint fails.

A failing test needs the same comparison by hand. Commit or stash, check out
the base's version of the code under test (`git checkout origin/main -- <file>`),
rerun, then `git checkout HEAD -- <file>`. Report it as pre-existing only if it
fails there too.

### Live evidence

UI changes need before/after screenshots. Get them from a dev server with
throwaway state and dummy fixtures, never from Yair's live install or real
paths.

1. Build fixtures under one root, e.g. `/tmp/t3dev/fixtures`: small git repos
   (`git init`, a commit), an outside folder, a real media file if media is
   involved (`ffmpeg -f lavfi -i sine=d=4 x.mp3`). The paths will show up in
   screenshots, so make them read as obviously made up.
2. `$S/t3dev start --home /tmp/t3dev/home`, with the branch under test checked
   out. It strips the live service's `T3CODE_*` environment, which would
   otherwise aim the dev server at the live port and state, and it refuses a
   home inside `~/.t3`. It prints the web URL and a pairing URL.
3. Drive it with `PAIR_URL="$($S/t3dev pair-url --home /tmp/t3dev/home)" $S/shot.mjs steps.json`
   (the `PAIR_URL` prefix is only needed the first time a browser profile is
   used). The step format is in the script header, and it exits 1 if any step
   failed. Add a project with the fixture repo, then send the agent
   a prompt that makes it use tools and reply the way the bug needs, e.g.
   "use the Read tool on X, run `cd Y && ls raw`, then reply with these
   relative links". A cheap model is fine, and its real tool calls are the
   point. Pull the facts out with `eval` steps (hrefs, `audio.duration`,
   error text), not just pixels.
4. Before: stop the server, check out `origin/main` in the same checkout, start
   it again on the **same home**, and run the same steps with the same clips.
   After: switch back to the branch and repeat. Thread state persists in the
   home, so both builds render the same agent reply. Panels remember whether
   they were open, so close them conditionally in an `eval` rather than
   toggling them.
5. `$S/beforeafter before.png after.png out.png` stacks each pair with
   labels. Look at every image before using it. Tooltips get clipped and
   panels left open spoil shots.
6. `$S/t3dev stop --home /tmp/t3dev/home` stops exactly the processes that
   start launched, including children that outlive the runner. Then restore `apps/web/src/routeTree.gen.ts`, which the dev
   server rewrites, and never `git commit -a` while it's modified.

### Real-data replay (optional, private)

If the bug is about how real threads render, run the change over Yair's own
history. Snapshot the database with SQLite's backup, which includes the WAL
(a plain `cp` of a live database can miss committed data):
`sqlite3 -readonly ~/.t3/userdata/statev2.sqlite ".backup /tmp/t3-replay.sqlite"`.
The frozen V1 `state.sqlite` holds threads from before 0.1.0. Open the copy
read-only and count outcomes: fixed, unchanged, regressed, moved from one
existing file to another. Count the change's raw proposals as well as its
final behaviour, or a safety gate in the replay hides the cases it blocks.
Keep "intent unknown" as its own class, and check a target's dates before
calling it a regression: disk state today is not disk state then.
[`../examples/file-links-v2/`](../examples/file-links-v2/README.md) is the
current harness. It reads the V2 schema, runs main's real server search and
models web and mobile separately, and its README lists the setup and the
schema notes. The older
[`../examples/replay-file-links.ts`](../examples/replay-file-links.ts) (V1
schema, from #20861) is the shortest example of the shape. In the PR, report
only counts. **Delete the copy** when
you're done, and say that you did.

## 3. Adversarial review

Last time this found the most important design flaw: a working link could
silently move to another file.

## 4. Publish

- Squash into one commit. The title is a plain-language conventional commit
  describing the outcome. The body says why, ends with `Fixes #<n>` and the
  `Co-Authored-By` trailer.
- Body: their template's four headings, in this order. Scope and approval
  links the issue and the triage comment. Verification covers the live table
  or screenshots, focused tests, typecheck and lint against main, the
  adversarial review, and **Not checked** (device, other providers,
  desktop…). The last line names the model and harness, e.g. "Written by
  Claude Opus 5.5 in Claude Code; reviewed by GPT-6.1-Sol in Codex.", followed
  by the Claude Code attribution line.
- Push the evidence branch first (a `git init` scratch repo, orphan commit,
  `git push https://github.com/yair/t3code.git HEAD:refs/heads/evidence/…`),
  then check that every `raw.githubusercontent` URL returns 200. Push the code
  branch with `git push fork`, then `gh pr create -R pingdotgg/t3code --head
  yair:<branch> --body-file …`.

## 5. Babysit

- `action_required` on every workflow means a maintainer has to approve CI
  for a fork PR. Nothing failed. Say so and wait.
- Bots: Macroscope posts Correctness and Approvability checks and inline
  findings; CodeRabbit runs on some PRs.
- After a rebase, rerun all the focused checks and a quick live check.
- A maintainer may take the PR over and rebuild it on main themselves.
  #20861 was taken over to be rebuilt as a stack, with credit.

## Gotchas

- An agent session runs *inside* the live T3. Its environment carries
  `T3CODE_HOST`, `T3CODE_PORT=3773` and `T3CODE_HOME=~/.t3`. A dev server
  started without `t3dev` would bind the live port or read live state.
- `pkill -f <pattern>` from the Bash tool also matches the tool's own shell
  and kills it (exit 143/144). Kill by PID or process group; `t3dev stop`
  does.
- A fresh browser profile is not paired. The symptom is WebSocket "HTTP
  Authentication failed" in the console and an empty app.
- The repo's toolchain needs no global install: `pnpm install`, then
  `npx vp …`. Don't run tool installers (vite.plus, nvm, rustup and the
  like) that edit shell rc files or `~/.config`. Those files are chezmoi
  dotfiles shared by every machine, and an edit there pages each host's
  updater until someone merges it. If a tool must be on PATH, set it in
  the command and tell Yair.
- Web's `pnpm test` includes a browser project that needs Playwright's
  headless Chromium. If it fails with "Executable doesn't exist", run
  `pnpm exec playwright install chromium-headless-shell` in `apps/web` (it
  writes only to `~/.cache/ms-playwright`). Running `vp test run` from the
  repo root runs browser suites without a browser, and they fail by the
  hundred; use each package's `pnpm test`.
