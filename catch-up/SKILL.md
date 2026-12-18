---
name: catch-up
description: Get Yair back into an old agent thread with little reading, or clear it out when its work is no longer needed. Inventories what the thread owns (Engine tasks and MRs, worktrees, GitHub PRs, brain todos), checks each against live state, then either drops it (abandons the thread's own Engine tasks, cleans up, runs closeout and settles) or continues it (offers to land what is approved, rebases only when needed) and ends with a 15-second summary. Use when the user says "catch up", "catch me up", "where were we", "where does this stand" or "is this still needed" in a thread that has been idle.
---

# catch-up — back into an old thread, or out of it

Adapted from `catch-up` in [t3dotgg/tstack](https://github.com/t3dotgg/tstack)
(MIT, © 2026 Theo Browne), for Engine tasks, T3 threads and Yair's rules.

The goal is minimal reading for Yair: either the thread's work is still
needed and he gets a short summary with one next step, or it isn't and the
thread ends cleanly, settled, with nothing dangling.

## What "catch up" authorizes

Without asking, for this thread's **own** work only:

- `engine task abandon` on Engine tasks this thread filed, grabbed or
  claimed, when the evidence for dropping them is clear (see 2);
- `engine worktree rm` for those tasks once they are `done` or
  `abandoned`, and stopping processes this thread started, by recorded
  handle, except anything that can post into the thread;
- rebasing a task branch in its own worktree when step 3 says it is needed,
  and `engine submit CHANGE` after that;
- landing an `approved` change of a task the thread owns and still wants,
  when landing pushes nothing: every repository it lands in has
  `push_on_land` false (`engine repo show REPO`);
- settling the thread at the very end of a drop, when closeout is clean.

Always ask first, in one question that lists every item:

- anything on GitHub: closing a PR or issue, commenting, pushing, rebasing
  a PR branch that is already pushed. Yair's rule is that agents act on
  GitHub in his name only for an action he asked for;
- landing an `approved` change that pushes: when any repository it lands
  in, changeset members included, has `push_on_land` true, Engine pushes,
  so it is asked like any other GitHub push, unless Yair already said, for
  that change, to land it;
- anything that isn't this thread's: another session's task, claim, files or
  worktree, a teammate's PR.

Never, even when asked to do it for him: adjudicate. Every verdict (land,
abandon a change, uphold or overrule a finding) is Yair's; you may only lay
the question before him.

Use your genius's own actor as `--by`, never `yair`. Engine ids may be
shortened to 8 characters; session ids never.

## 1. Inventory: what does this thread own?

Old threads are often compacted, so read the record, not your memory.
`closeout` below means `scripts/closeout` in the closeout skill's directory.

```
closeout check --json      # candidates: tasks, MRs, dirty files, commits, jobs, wake-ups
closeout digest            # the user's asks, promises, files and commands
```

Treat closeout's list as candidates, not ownership: it also lists tasks the
thread only commented on, and failed claim attempts. A task is the
thread's own only when the digest or `engine task show` shows this thread
filed, grabbed, or successfully claimed it (and the claim is still yours).
Mutate nothing you haven't shown to be the thread's own.

Add what closeout doesn't list:

- GitHub PRs and issues this thread opened or watches (T3's
  `list_thread_pull_requests`, and links in the digest);
- brain todos this thread created (`brain remember --kind todo` in the
  digest);
- for each Engine task: `engine task show TASK` and, for each change,
  `engine mr show CHANGE` (status, verdict, who it waits on).

If the thread owns nothing at all, say so in one line and offer closeout.

## 2. Is each item still needed?

Check each against live state, never against the transcript.
`git fetch origin` in the repository first.

- **Already finished?** Task done or abandoned, change landed, PR merged or
  closed.
- **Does the problem still exist** on the base branch? It may have been
  fixed, removed, or made moot by a newer design. Read the code; a passing
  grep is not proof.
- **Did someone else cover it?** Another Engine task or change
  (`engine task list --all`, searched by the task's keywords), a commit on
  the base, an upstream fix, a teammate's further-along PR.
- **Is it still worth Yair's attention?**

Give each item a verdict:

- **DROP** only when the evidence is clear, and you can cite it (a commit,
  a landed change id, a file that no longer exists).
- **CONTINUE** when the work is still needed, or when dropping is a
  borderline call.

The thread as a whole drops only when every item drops. Then do all of
2A. In a mixed thread, do only 2A steps 1 to 4, for the dropped items
only, then 3 for the rest, and report both. A mixed thread is still live:
don't run closeout and don't settle it.

## 2A. DROP

1. **Engine.** For each dropped task this thread owns that isn't already
   `done` or `abandoned` (Engine refuses to abandon those; they need only
   step 4's worktree check):

       engine task abandon TASK --by ACTOR --note "<reason, citing the evidence>"

   This also abandons its live changes and releases its locks. If another
   task or change superseded it, name that id in the note. Skip, and ask
   about, a task that another actor holds or that has an `approved` change:
   an approved change that is no longer wanted is Yair's call.
2. **GitHub** (ask first, see above). Propose closing this thread's PRs and
   the issues it opened, each with a one-line reason. When ours yields to a
   teammate's open PR, leave the shared issue open for theirs, and propose
   a comment on their PR linking ours. Follow the repository's comment
   conventions (the `upstream` skill and its repository profiles).
3. **Brain.** Close the thread's obsolete todos:
   `brain update ID --status done --body "<old body> Dropped: <reason>"`,
   after checking the id is a todo this thread created.
4. **Clean up.** `engine worktree rm` only for worktrees of tasks the
   thread owns (step 1's test) that are now `done` or `abandoned`, whether
   step 1 abandoned them or they were already terminal. Leave the worktree
   of a task you skipped in step 1 until Yair decides.
   Stop processes and jobs this thread started, strictly by recorded handle
   (task id, or a PID after checking its command line), never by port, name
   or pattern. Leave alone anything that can post into this thread (an
   Engine follow, a scheduled task, a cron sender, a PR watch): those are
   closeout's wake-up questions, and Yair decides them. Leave anything you
   didn't start, shared data and other sessions' dirty files alone, and
   note them.

Steps 5 and 6 are for a thread that drops as a whole.

5. **Close out.** First, if any decision from steps 1 or 2 is still
   Yair's (an `approved` change he hasn't said to drop, a task another
   actor holds, a GitHub action), stop here and ask. closeout lands
   `approved` changes on its own, so running it now could land the very
   work you meant to drop. Resume only once each one is resolved. Then run
   the `closeout` skill in full. It asks about wake-ups, files what was
   learned, and writes the debrief. Its own "fix what needs nobody" step
   stays inside this skill's rules: closeout counts a task the thread
   only commented on as its own, so before it lands, files, submits or
   removes anything, check the item against step 1's ownership test and
   the ask-first list above, and ask about whatever fails either.
6. **Settle.** Only when closeout ended clean (`closeout check` exits 0,
   its debrief is filed, and Yair kept no wake-up) and every step above
   succeeded: call T3's `t3_thread_organize` with `settle` as your last tool
   call. Otherwise leave the thread unsettled and report what blocks it.
   When Yair kept a wake-up, snooze instead, as closeout says.

## 3. CONTINUE

### Rehydrate

For an Engine change, `engine mr read CHANGE` gives the thread of review;
`engine mr workpack CHANGE` writes `.engine/RESUME.md` in its worktree.

### Modernize only when it is needed

A rebase recaptured by `engine mr refresh` clears the change's reviewer
verdict, and starts no new review; `engine submit CHANGE` is what sends the new
head through review again. Either way it needs a fresh review and, after
that, Yair's verdict again. So don't rebase by reflex.

**The base.** For an open Engine change, compare against the base the
change records (`engine mr show CHANGE`; `mr open --base` can override the
repository's default); for work with no change yet, the repository's
configured base (`engine repo show REPO`). Use that branch as the canonical
checkout has it locally: Engine lands there, and it can be ahead of
`origin`. Call that
`BASE` below. For a GitHub PR, `BASE` is `origin/<base branch>` after
`git fetch origin`.

**Rebase triggers.** Rebase only for one of: a conflict with the base,
conceptual drift (below), or a returned change you are reworking anyway.
A base that merely moved on is no trigger. A clean worktree is a
precondition for any rebase, never a reason for one.


| State | Do |
|---|---|
| `approved` | Land it, asking first if it pushes (see "What catch up authorizes"): `engine mr land CHANGE --by ACTOR`, or, when the task has worktree changes in several repositories, `engine changeset land TASK --by ACTOR` (Engine refuses to land those one by one). A changeset lands every approved change of the task, so name each one in any question, and hold the landing while any of them is marked DROP or has a decision pending. When the task mixes an in-place change with worktree changes, Engine lands neither: report the set to Yair for a landing decision. |
| In review, held, or waiting on Yair's verdict, and still lands cleanly | Leave it, even with nonblocking findings on it. Report who it waits on and the findings. |
| `returned` (the status, not merely a finding) | Fix in the task worktree, rebasing in the same step if the base moved under it, then `engine submit CHANGE`. |
| Conflicts with the base, or conceptual drift (below) | Rebase in the task worktree, then `engine submit CHANGE`. |
| Commits in a worktree, no change opened yet | Rebase only on a trigger, and only if the worktree is clean. Leave dirty edits untouched. |
| In-place change (repository lock) | Never rebase. Follow the Engine guide's in-place procedure. |
| GitHub PR | Rebase locally if needed; ask before pushing. |

**Does it still land cleanly?**
`git merge-tree --write-tree BASE BRANCH` exits 0 when there is no
textual conflict. Landing replays commits one at a time, so treat this as a
first check, not proof.

**Conceptual drift.** A clean merge doesn't prove the change still fits.
List what moved under it:

    git log --oneline $(git merge-base BASE BRANCH)..BASE -- <paths the change touches>

Read those commits. Look for changed APIs or invariants, deleted or moved
paths, or a newer way of doing the same thing. If the goal still holds but
the implementation no longer fits, stop before rebasing and describe the
smallest credible rewrite in the summary.

**Rebasing.** Keep the branch linear: rebase onto the base, never merge the
base in (Engine lands commit by commit). Compare with
`git range-diff OLD_BASE..OLD_HEAD BASE..HEAD`, run the focused checks for
the touched area, then `engine submit CHANGE --by ACTOR --lineage LINEAGE`
for the change you reworked. Name the change, not the task: given a task,
submit picks its most recently updated change, which in a multi-repository
task can be a sibling. It refreshes the change (rerunning its stored
evidence command) and sends it to review. Only a task with no change yet
is submitted by task id.

### Summarize

Leave the thread unsettled. Write for a 15-second read, with no commit logs
and no diff play-by-play:

- **What this is:** one sentence on the problem and why it still matters.
- **Where it's at:** task and change ids (8 characters), PR links, what is
  built, what you landed or rebased, and who it waits on now (Yair's
  verdict, a reviewer, this thread, CI).
- **What's left:** one to three bullets of real blockers or remaining work.
- **Next step:** one concrete action or one decision, recommendation first.

Add one line for each item you dropped, with its evidence, and one for each
item you left alone because it isn't this thread's.
