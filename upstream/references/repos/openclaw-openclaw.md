# Profile: openclaw/openclaw (OpenClaw)

OpenClaw runs the family's assistants (Zeresh, Junior, Fay, David) on enya.
Most of our upstream work there is reporting regressions and following fixes
into a release, rather than writing PRs. zeresh-ops does that work: its
`reference/upstream.md` (yair/zeresh-ops) holds the table of followed items
and the evidence behind them. This profile holds the rules for writing to
OpenClaw on GitHub. Last checked against openclaw/openclaw main `e143cca4`
(2026-12-18): `CONTRIBUTING.md` and `.github/pull_request_template.md`. The
sources win over this digest.

## Who does what

| | |
|---|---|
| Engine | genius `zeresh-ops` (zops@enya) for OpenClaw and its Codex runtime |
| Filing account | `yair`. zops@enya has no `gh` login: its only token is a notifications-only PAT, so it reads but can't write. It drafts; Yair, or a session he names on a host that can write (zhizi), posts the draft verbatim after his go-ahead |
| Drafts | a Markdown file in zeresh-ops `reference/` (e.g. `oc-issue-88312-rootcause-comment.md`), with an HTML comment at the top saying where it goes, or the task comment |
| Following | the follow list is Yair's GitHub subscriptions (anything he filed or commented on). zeresh-ops' ops-desk poller (`scripts/oc-upstream-poll.sh`, a wrapper around t3-inbox's `helpers/gh-watch`) wakes its ops-desk T3 thread on new activity and on each new stable release. To follow something new, Yair's account subscribes to it (a publication, so it needs his go-ahead); the recipe is in zeresh-ops `reference/upstream.md`, "The desk" |
| Related upstream | openai/codex (the Codex runtime OpenClaw drives) is also zeresh-ops' to follow, and the same filing practice applies there: drafts through Yair, regression reports built as in step 1 below. Its rules are its own: read its `CONTRIBUTING.md`, issue forms and PR template; nothing else in this profile applies to it |

## 1. Problem first

- Why reports must be decision-ready here: the bottleneck is maintainers'
  product decisions, not code. In October 2026 the open issues held about
  3,000 labelled `clawsweeper:needs-product-decision` and 2,700
  `needs-maintainer-review`, against about 260 whose fix shape was clear.
  `needs-live-repro` is common too, so our deployment's observations
  (versions, logs, what a swap of versions changed) are worth more than
  code reading.
- If an issue we filed gets no maintainer reply, we pick the fix shape and
  open the PR ourselves (Yair, 2026-10-12, on #169927, as zeresh-ops
  records it). Set the deadline on the Engine task when filing. The PR still
  needs Yair's go-ahead to publish, like anything else.

- Routing (CONTRIBUTING): a bug or regression → the Bug report form (repro
  steps, expected vs actual, version, OS, model/provider route when relevant,
  logs, impact). A feature or architecture change → a Feature request or
  Discord first; most features are expected to be third-party plugins.
  Setup questions go to community.openclaw.ai, not GitHub. Security issues go
  to security@openclaw.ai, never a public issue.
- For agent-authored or non-trivial work, create or reuse the issue first,
  then open the PR against it. Bugs and very small fixes may go straight to a
  PR.
- Don't guess whom to tag: forms, labels and CODEOWNERS route the work.
- A regression report that gets acted on carries a version bisect done by
  swapping versions on the same machine against the same state, what was
  ruled out, the workaround that restored service, and possible directions,
  and offers to share the scripts. #88312 is the model: the report is
  `reference/oc-issue-5.27-regression-draft.md` and the root-cause comment
  `reference/oc-issue-88312-rootcause-comment.md`, both in yair/zeresh-ops.
- No refactor-only PRs, and no test or CI PRs for failures already red on
  main CI.

## 2. Fix

- Node 24.24+ LTS or 26.15.1+; `pnpm install --frozen-lockfile`, one
  physical install per checkout. Focused tests: `pnpm test <file>
  --maxWorkers=1`, plus targeted typecheck, lint and format; extension work
  uses `pnpm test:extension <name>`. PR CI runs the full suite.
- American English in code, comments, docs and UI strings.
- Never edit `CHANGELOG.md` or `CHANGELOG/**`: release tooling writes them.
- Visual changes follow their PR visual-proof standard (clean and annotated
  before/after).
- Their local review (autoreview or local ClawSweeper) is encouraged before
  the PR; our adversarial review covers the same ground, so say which ran.

## 4. Publish

- Title: `type: <what changes for the person affected>`, types feat, fix,
  improve, refactor, docs, chore. Name the symptom or outcome, not the
  implementation ("fix: keep automations running when you open another
  chat", not "fix(cron): guard missing session IDs…").
- Body: the template's headings, **What Problem This Solves**, **User
  Impact**, **Why This Change Was Made**, **Evidence**, and a visible
  `Closes #<n>` or `Related: #<n>` line. Write for someone who uses OpenClaw
  but hasn't read the code. Evidence says what was checked, what was
  observed and what remains unknown.
- No AI disclosure is required ("AI PRs are first-class citizens"); our
  model-and-harness last line is still added.
- Leave **Allow edits by maintainers** on.
- At most 20 open PRs per author; above that, PRs are auto-closed.

## 5. Babysit

- When ClawSweeper, Barnacle or a maintainer asks for context or evidence,
  edit the PR body (it is the durable explanation) and leave only a short
  comment pointing at the update.
- After a CI failure, `pnpm test:ci-failed <pr>` classifies it; fix new
  failures, rerun with `--run` until they pass locally, then push once. Don't
  rerun CI to chase green.
- Bots close things: clawsweeper closes issues as "already implemented",
  and a stale bot closes PRs after inactivity. Neither is a maintainer's
  decision. Check whether the fix actually exists and in which release, and
  revive through #clawtributors on Discord (a human, through Yair) when it
  matters.
- A fix merged to main isn't shipped until a release contains it. Release
  branches fork from main and get fixes by cherry-pick, so check the release
  tag or branch, not main, before telling anyone it shipped.
