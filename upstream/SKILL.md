---
name: upstream
description: >
  Contribute to a GitHub project whose merges someone else decides, such as
  pingdotgg/t3code (T3 Code) or openclaw/openclaw, from Yair's account and
  fork. Covers checking the problem is wanted, filing a decision-ready issue,
  fixing in the project's idiom, adversarial review, a PR in their template,
  comments that say which model wrote them, and babysitting bots, CI,
  rebases and related PRs. Per-repository profiles hold each project's rules
  and tooling. Use when asked to report or fix something upstream, file an
  upstream issue, open, update or rebase a PR on someone else's repository,
  comment on an upstream issue or PR, answer review bots, or watch one. Not
  for Yair's own repositories (Engine lands those) or for running T3 or
  OpenClaw on our machines.
---

# upstream: contributing to GitHub projects we don't own

Upstream projects owe us nothing. A report or PR that ignores their rules is
closed, however good it is, and anything we post goes out under Yair's name.
This skill is the general route; each project's own rules and tools are in
its profile.

This replaces `t3code-upstream` (renamed 2026-12-18). The PR, babysitting and
comment rules are adapted from `file-pr`, `babysit-pr` and
`leaving-pr-comments` in [t3dotgg/tstack](https://github.com/t3dotgg/tstack)
(MIT, © 2026 Theo Browne), and `scripts/pr-wait` is from there.

## Repository profiles

| Repository | Profile |
|---|---|
| pingdotgg/t3code | [`references/repos/pingdotgg-t3code.md`](references/repos/pingdotgg-t3code.md), its rules digest, and the dev-server tools in `scripts/t3code/` |
| openclaw/openclaw | [`references/repos/openclaw-openclaw.md`](references/repos/openclaw-openclaw.md) (which also says how openai/codex differs) |

Read the profile first; it wins over this file where they differ. With no
profile, read the project's `CONTRIBUTING.md`, issue forms, PR template,
`AGENTS.md` or `CLAUDE.md`, and a few recently merged PRs before writing
anything. The second time we contribute to a project, write its profile as
part of that task.

## Tracking and approval

- One Engine task per upstream issue or PR, under the genius that owns the
  area (`zhizi-admin` for T3, `zeresh-ops` for OpenClaw). Engine never lands
  it, because upstream decides the merge. Close the task when the issue or PR
  closes, and note the outcome.
- **Nothing is published without Yair's go-ahead for that action**: filing
  an issue, a comment or review reply, pushing to the fork, opening or
  editing a PR, closing, resolving a thread, subscribing. Show him the exact
  text first.
- When he asks you to babysit a PR, that covers routine work on that PR
  only: pushing fixes and rebases to its fork branch, replying to bot
  findings, and resolving those threads. Comments to people, on other PRs or
  issues, closing, and anything that grows the PR still need their own
  go-ahead.
- Posts go out as Yair from a session that can write (`gh` logged in, as on
  zhizi). A session that can't write, such as zops@enya, drafts the exact
  Markdown in a file or the task comment and hands it over; it never posts.
  A refused push or permission is the answer: stop and report it, and never
  try another credential, key or transport.
- Personal data stays out of anything published: no real paths, hostnames,
  thread contents, client names or tokens. Use made-up paths in repros and
  fixtures. Check the whole text, quotes and attachments included, before
  posting.

## 1. Problem first

- Read the whole issue, every comment included. Later comments often add
  cases the first proposed fix misses.
- Check the project wants it: many require a triaged issue, or approval for
  features, before a PR (see the profile).
- Look for competing work: `gh pr list -R OWNER/REPO --search "<terms>"`, and
  the issue's cross-references (`gh api repos/OWNER/REPO/issues/<n>/timeline`).
  If a fix is already merged, find the release that contains it
  (`git tag --contains <sha>`) and compare it with the version we run before
  calling anything a bug.
- **Filing an issue:** use their issue form. Make it decision-ready: what
  fails and the impact, a minimal repro with made-up paths, expected against
  actual, versions (a bisect if you have one), what you ruled out, the
  workaround if any, and an offer to implement. Lead with the conclusion.
  Decision-ready means a maintainer can choose a fix from the report alone:
  link the related issues and PRs, point at the code with line links into
  current BASE pinned to a commit, and name two or three fix shapes with
  their trade-offs and the one we'd pick. Observations from our own
  deployment are worth including: a live reproduction is often what
  maintainers lack. The body ends with the model-and-harness line (step 4).

## 2. Fix

- Find the base PRs target: the profile or `CONTRIBUTING.md` names it, else
  the default branch (`gh repo view OWNER/REPO --json defaultBranchRef --jq
  .defaultBranchRef.name`). BASE below means that branch.
- Branch `fix/<slug>` from fresh upstream BASE, push only to the fork
  remote, never to upstream.
- One underlying problem per PR. Count defects, not issues: a useful
  adjacent fix is a second PR.
- Write in the project's idiom (the profile, `AGENTS.md`, neighbouring code).
  Keep your footprint small in files that churn.
- Focused checks: tests for the touched code and its neighbours, typecheck,
  lint and format for the touched packages. Don't repeat a passing check
  until the code changes. Main is rarely clean, so compare with the merge
  base: report a failure or lint finding as pre-existing only if it occurs
  there too, and add no new ones.
- Evidence: UI changes need before/after captures from throwaway state and
  made-up fixtures, never a live install or real data. Host evidence on
  GitHub (an orphan evidence branch on the fork, raw URLs pinned to the
  commit SHA), never in the PR branch.
- Keep a permanent test only if it clears the project's bar; otherwise write
  `Tests kept: none` and show the proof (repro output, a temporary test run,
  before/after captures).

## 3. Adversarial review

Before anything is published, have the other lineage attack it: from Claude,
`delegate_task` to Codex in T3 (`~/.local/bin/codex-run` elsewhere); from
Codex, a Claude model. Give it the issue, the diff and the evidence, and ask
for concrete failing inputs. Fix what holds up and list it in the PR's
verification. For a design choice before coding, use the `second-opinion`
skill instead.

## 4. Publish (after Yair's go-ahead)

- Check that no PR exists for the branch yet, and review the diff against
  the base.
- **Title:** the project's convention (recent merged PRs show it), in plain
  language about the outcome, not the mechanism:
  - ❌ `perf(server): negotiate permessage-deflate on the websocket`
  - ✅ `perf(server): cut websocket frame size by 70%+ with gzipping`
- **Body:** their template's headings, in their order. Open with the problem
  as the user meets it, then the fix in a sentence or two; keep the
  implementation inventory out of the opening. Verification says how the
  change was proven and lists what was **not checked**. Link the issue the
  way they ask (`Fixes #n`, `Closes #n`, `Related: #n`).
- **Last line of every PR and issue body:** the models and harnesses that did
  the work, by the human-readable names the harness or catalog reports, e.g.
  "Written by Claude Opus 5.5 in Claude Code; reviewed by GPT-6.1-Sol in
  Codex." Never omit a model because it is unfamiliar, and never substitute
  another's name; use the harness name alone only when it exposes no model.
  Then the attribution line if the harness has one.
- Open a ready PR, not a draft, so the review bots run, unless the project
  says otherwise. If `gh pr create` fails on the GraphQL rate limit, use REST:
  `gh api repos/OWNER/REPO/pulls -f title=… -f head=yair:<branch> -f base=BASE -F body=@<file>`.
- In T3, run `link_pull_request` on the PR URL at once.
- If a related or competing PR exists, comment there (step 5) with a short
  table of how the two differ, and who rebases if both land.

## 5. Comments

Every comment an agent writes for Yair's account starts with this note, the
reply itself below it:

```md
> [!NOTE]
> 🤖 **<model> responding on behalf of Yair**

<the reply>
```

- That covers issue and PR comments, inline review comments, replies to bots
  and reviewers, and the reason given before resolving or dismissing a
  finding. It doesn't cover PR or issue bodies or commit messages (they end
  with the model line instead), or text Yair wrote himself and asks to post
  verbatim. A draft an agent wrote keeps the note, even once Yair has
  approved it.
- `<model>` follows the same naming rule as the model line. One note per
  comment: no second attribution, heading, rule or signature.
- Lead with the conclusion, cite the code, check or reproduction, keep it
  short, and keep verified facts apart from judgment. No thanks, filler or
  status narration, and no comment that doesn't serve the request ("still
  waiting" never does).
- Preview the Markdown before posting. Afterwards, check that GitHub returned
  the comment's URL, and resolve a thread only after its reply is posted.

## 6. Babysit

- **Waiting:** never a hand-written polling or `sleep` loop.
  - In T3: handle the current checks and comments, then `watch_pull_request`
    and end the turn. `unwatch_pull_request` before handing back, blocking or
    asking Yair a question.
  - Outside T3: `scripts/pr-wait`, from this skill's directory. Always give
    the full PR URL (or `--repo OWNER/REPO`): with a bare number it takes the
    repository from the current checkout, which may be this skills repo.
    Pick `--until` for what the project runs:
    - `ready` (the default) also waits for a Greptile or Macroscope review of
      the head and no unresolved threads, so use it only where one of those
      bots reviews PRs;
    - `green` waits for the required checks (all checks when none are
      required), for projects with CI but neither bot;
    - `any-change` stops at the first event, for projects with no CI at all.
    It exits 0 when the chosen condition holds or the PR merged, 1 when it
    can't hold without action (a failed check, a conflict, a closed PR, or
    `ready` blocked by threads or `BEHIND`), and 2 on bad input.
  - An issue with no PR, or a long wait for a release: t3-inbox's
    `helpers/gh-watch` wakes the thread on GitHub activity.
  - A wake that needs nothing ends the turn silently.
- Act only on checks and comments newer than the last push. Tell real breaks
  from CI flakes. `action_required` on a fork PR means a maintainer must
  approve the workflows; nothing failed, so say so and wait.
- **Bot findings:** check each one against the source. Read
  `.macroscope/check-run-agents/*.md` first if the repository has it. Fix
  real ones in a new commit, not a force-push, so reviewers see the delta;
  reply on each thread with the commit SHA and what changed. Dismiss false
  positives with a reason and resolve the thread. CodeRabbit is advisory:
  fix the real bugs it finds, but never wait for it. Keep the PR body's
  numbers (test counts and the like) current.
- **Size:** prefer deleting or narrowing code. If review fixes start to grow
  the PR meaningfully, stop and ask Yair.
- **Rebase** onto fresh upstream BASE when GitHub reports a conflict
  (`DIRTY`), when it reports `BEHIND` and the project requires an up-to-date
  branch, or when new base commits touch this PR's files. `watch_pull_request`
  reports conflicts but not `BEHIND`, so fetch and check before calling the
  PR ready. In files upstream has reworked, take theirs and re-apply your
  change by meaning rather than merging hunk by hunk. Rerun the focused
  checks.
- If a maintainer takes the PR over, stop pushing. Check their plan against
  the PR's cases and say so if one would be lost. If another PR makes ours
  obsolete, unwatch, report it, and ask before closing.
- We never merge upstream. When the PR is ready, unwatch and report it.

## Gotchas

- GitHub's GraphQL budget runs out under heavy watching. Check it with
  `gh api rate_limit --jq .resources.graphql` and switch to REST
  (`gh api repos/OWNER/REPO/pulls/<n>`, `…/commits/<sha>/check-runs`).
- Bots close things too (stale bots, "already implemented" sweepers). That
  isn't a maintainer's decision: check whether the fix exists, and in which
  release.
- Merged to main isn't released. Projects that cut release branches ship a
  fix only once it is cherry-picked into one.
