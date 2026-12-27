---
name: closeout
description: Close out an agent session cleanly before it is settled or abandoned. Checks that everything the session meant to do is done, filed as an Engine task, or a brain todo; that its Engine tasks and MRs are landed or deliberately parked; that it left no uncommitted files, unsubmitted commits, undeployed changes or running jobs; asks about anything that can still wake its T3 thread once settled (Engine follows, scheduled tasks, cron senders); that what it learned is in brain; and finishes with a debrief filed to brain. Fails with a numbered list of exactly what is left, and halts to ask about other sessions' mess it finds on the way. Use when the user says "closeout", "close out", "wrap up", "are we done here", "can I settle this", "what's left in this session", or at the natural end of a session's work.
---

# closeout — leave a session settled, or say exactly why not

A session is done when nothing it started is dangling and someone looking
at it later can tell what happened without scrolling. This skill gates
that. Its last act is a debrief in brain; after that the user can settle
or close the session. (`settle` is T3's own action; this skill never
writes T3 state, it only says when settling is safe.)

The checker is `scripts/closeout` (Python, stdlib only, read-only). It
finds the running session on its own (`$CLAUDE_CODE_SESSION_ID`, the
`claude --resume` / `codex resume` ancestor, or the newest transcript for
the directory); pass `--session ID-or-transcript-path` when it can't.
In the commands below, `closeout` means the `scripts/closeout` file in
this skill's directory.

Work through the steps in order. Do not skip ahead to the debrief.

## 1. Mechanical check

```
closeout check
```

The first line is the verdict: `CLEAN`, `NEEDS WORK (…)` (exit 1) or
`NEEDS YOU (n item(s) from other sessions, m wake-up(s) to decide)` (exit 2).
Numbered lines are
open items, each with a `->` next action. What it checks:

| area | what blocks |
|---|---|
| git | files this session wrote that are still uncommitted, in canonical checkouts or worktrees; commits ahead of upstream that this session made |
| engine | tasks this session claimed or worked that are open with no live MR; MRs not landed (`approved` is `AUTO`: land it); in-place repository locks still held |
| deploy | changes not yet live, per the repository's deploy model (see [references/deploy-models.md](references/deploy-models.md)) |
| live | files written outside any repository, unless a repository owns an identical copy |
| procs | shell jobs the session started that are still running |
| FOREIGN | dirty files in the same repositories that this session did not write |
| WAKE | automations that can still post into this session's T3 thread once it is settled: open Engine follows on its inbox (except one marked `ends_when_settled: true`, a finished task's, which Engine ends once the thread is settled: listed as INFO); T3 scheduled tasks bound to it that can still run (its own inbox excepted); delegated work and T3 workflow runs reporting to it; T3 PR watches on it (these work the other way round: settling the thread ends them); crontab lines, `at` jobs, and files that name the thread or its inbox in the config directory (`$XDG_CONFIG_HOME`, `~/.config`), every systemd user-unit directory (systemd's own lists: the running manager's `UnitPath` and `systemd-analyze --user unit-paths`, which includes `~/.local/share/systemd/user`, `/usr/local/lib/systemd/user` and `$XDG_RUNTIME_DIR/systemd/transient` where `systemd-run --user` timers live; symlinked ones at their target), `/etc/systemd/user`, `/etc/cron.d` and `/etc/crontab`. Each one is a question for the user (step 4), never something to end on your own. A source the checker couldn't read (Engine down, T3's database locked, the scan out of time) is an `unchecked:` WAKE item: the gate fails closed. Recent inbox senders are listed as INFO |
| PARKED | never blocks: untracked files hidden only by the repository's local `.git/info/exclude`. It is listed every time on purpose, as a reminder |

Authorship comes from the transcript: tool writes (Write/Edit/apply_patch),
plus the plain shell forms (`>`, `tee`, `cp`, `sed -i`, `curl -o`, …).
Anything written in a way the parser can't see shows up as FOREIGN, so
**check a FOREIGN item against your own memory of the session before
calling it someone else's.**

## 2. Intent and knowledge sweep (judgement)

The checker can't tell what was *meant*. Read the session. If the context
has been compacted, or the session was long, use the digest. It reads the
transcript from disk, so it covers what your context no longer holds:

```
closeout digest            # user messages, intent-like lines, files, state-changing commands, brain writes
```

Build three lists and resolve every entry:

1. **Intents.** Every request the user made, every "later / we should
   also / out of scope / next time", and every promise you made. Each
   one ends as **done** (point at the evidence), **an Engine task** (id),
   or **a brain todo** (id). A work item that belongs to a repository goes
   to Engine, filed for the genius that owns it (the `engine` skill says
   how). A personal or non-repository item goes to a brain todo.
   Something the user explicitly dropped needs nothing.
2. **Done claims.** Every "done", "landed", "deployed", "fixed" or
   "verified" in your own messages. Re-check it now against the system
   (MR status, `git log origin/main`, the live file, the service state),
   not against the transcript.
3. **Knowledge.** Facts, decisions, gotchas, preferences and working
   methods learned in the session that a future session would want.
   `brain search` first to avoid duplicates (update or supersede instead);
   then `brain remember` with the right kind, the project slug and
   entity refs. Corrections the user gave about *how to work* also go to
   the harness's own memory, if it has one.

## 3. Fix what needs nobody

Do these without asking, using the session's own Engine actor:

- land `approved` MRs (`engine mr land … --by ACTOR`) where the
  repository's rules let the session land
- file Engine tasks and brain todos for intents that are unambiguous
- write the brain entries from the knowledge list
- stop background jobs and monitors this session started and no longer
  needs. Wake-ups (step 4) are different: they are the user's call, even
  the ones this session made
- remove worktrees whose task is done (`engine worktree rm`)
- finish the session's *own* routine flow when the work is already
  complete and verified: commit on its task branch and `engine submit`

Never do these on your own: discard or delete work, push to a remote
outside the Engine landing flow, deploy to a live system, adjudicate a
change, decide an ambiguous intent, touch another session's files, or end,
move or pause anything that can wake the thread.
Those go to the user. When it is unclear which side something falls on,
ask. Asking costs a turn; guessing wrong can lose work.

Then run `closeout check` again.

## 4. Stop and ask: what is still open

If anything is open (own blockers, unresolved sweep items, FOREIGN or WAKE
items), **stop before the debrief**. For FOREIGN items, first find who
left them. The search is bounded by `--budget`, 20 seconds by default.
Pass all the paths in one call:

```
closeout whose PATH...
```

It reports, for each path: the session that wrote it (or the one that was
running when it changed), that session's T3 thread title, whether it is
live or settled, open Engine tasks that mention the path, and the last
commit that touched it.

Report to the user in this shape, verdict first. Always give session ids
in full: `claude --resume`, `codex resume` and transcript search take
only the whole UUID. Engine ids may be shortened; the CLI resolves
prefixes.

```
NEEDS YOU (4)
1. MR 3f2a… (task dacf…) in review, verdict land-candidate — adjudicate, or leave it in the queue?
2. ~/w/zhizi/scripts/foo.sh — this session wrote it, never committed. Keep (I commit + submit) or delete?
3. ~/w/zhizi/docs/mic-troubleshooting.md — not ours. Written by claude 0fd10795-… (full id; not running,
   not a T3 thread); open task 78277c9d "Commit the stray mic-troubleshooting files" covers it.
   Leave it to that task / resolve it here / route it to its session?
4. ~/w/zhizi/vmi2636596 — not ours, no recorded writer; T3 "Bakkies hosting company support"
   (settled) was running when it appeared. Leave / delete / file a task?
```

For each FOREIGN item, offer these options:

- **resolve here**: this session takes it on (file and claim a task, or
  fold it into the current one)
- **route to its session**: if that session is live, give the user a
  one-line message to paste into it
- **leave deliberately**: file an Engine task for it if none exists, or
  name the task that does

### Wake-ups: what can still post into the thread

Settling a T3 thread doesn't stop what posts into it, and each post makes
it active again. The user then has to come back and ask it to unfollow.
So before the debrief, list every automation that can post into this
session's thread and ask the user about each one. Two exceptions, both
below: a follow that Engine marks `ends_when_settled: true`, and a file
match you have shown to be inactive. **Never end, move or
pause one on your own**, not even one this session made, and not even a
follow that Engine opened by itself when this session ran `task new`,
`claim`, `grab` or `submit`.

An Engine follow marked `ends_when_settled: true` (`engine task follows`)
needs no question. Its task is finished, so it delivers only
comments, such as "deployed", and Engine ends it by itself at its next
warden run (every 15 minutes) after the thread is settled, archived or
deleted. The checker lists it as INFO ("ends when you settle"); leave it
alone. A snoozed or unsettled thread keeps it, and a comment that arrives
between settling and that warden run still wakes the thread.

The checker's WAKE items are the start. Then check what it can't see:

- **T3 scheduled tasks**, with T3's `list_scheduled_tasks` tool (pass
  `environmentId` for a thread on another machine). Use the checker's
  rule: a task bound to this thread is a wake-up when it can still run,
  that is, it is enabled and either recurring, a `once` that hasn't run,
  or a webhook other than the thread's own `Inbox`. A paused task can't
  fire, so it is no question for the user. The thread's own inbox only
  receives; its senders are the wake-ups (the follows, cron senders and
  inbox senders here).
- **Delegated work**: a `delegate_task` child still running
  (`task_status`). Its completion reports back here.
- **PR watches** (the checker's `prwatch:` items; `list_thread_pull_requests`
  shows them too) work the other way round. A `watch_pull_request` posts
  here on news while the thread is unsettled or snoozed, but settling or
  archiving the thread **ends the watch without a post** (T3 0.1.14,
  `PullRequestWatchReactor`; brain 96a69d9f). Snoozing keeps it. So the
  question for a PR watch is not whether it will wake the thread but
  whether the user wants settling to stop it: keep it (snooze, or leave the
  thread unsettled), let settling end it, or stop it now
  (`unwatch_pull_request`). Ack it when the user keeps it or lets
  settling end it, and say which in the debrief.
- **The harness's own schedules**: session crons and `/loop` wake-ups
  (Claude Code: `CronList`).
- **Inbox URLs this session handed out**: to a poller, another host,
  another account's crontab, another session. The digest shows them. The
  checker reads only this account's crontab and `at` queue, its config and
  systemd unit directories, and the system crontabs and user units in
  `/etc`. It can't see other accounts, other hosts, a script that builds
  the thread id when it runs, files over 64 KiB, files more than four
  directories deep, or files it can't read (it counts those in an INFO
  line).
- **INFO inbox senders** that look like automations and match nothing
  above, such as a poller that reads its thread id from somewhere else.

A file item says only that a file names the thread. Commented-out lines
are skipped, but whether the file can still run is for you to look up.
A disabled unit can still be started, so before you call a unit
inactive, check every way the unit can be activated, not only whether
it is enabled (`systemctl --user is-enabled UNIT`):

- it is running now: `systemctl --user is-active UNIT`;
- a timer: `systemctl --user list-timers --all` (the ACTIVATES column);
- a socket: `systemctl --user list-sockets --all`;
- a path unit: `systemctl --user list-paths --all`;
- a dependency: another unit that wants, requires or binds it,
  `systemctl --user list-dependencies --reverse UNIT`.

Those commands see only the units the manager has loaded. A unit that
isn't loaded yet can still start this one later, so ask systemd about
every unit file on disk too:

```
closeout unit-starters UNIT
```

It runs `systemctl --user show` on every unit in the directories the
running manager loads from (its `UnitPath`, and `systemd-analyze --user
unit-paths`): their files, the links in
their `.wants/`, `.requires/` and `.upholds/` directories, and the unit
owning each such directory or drop-in directory, file or not (links
followed, since systemd loads a linked file from its target). That loads each unit without
starting it and gives the dependencies that start another unit,
`Wants=`, `Requires=`, `BindsTo=`, `Upholds=`, `OnSuccess=`,
`OnFailure=` and `Triggers=` (a timer's, socket's or path unit's), as
systemd's own parser
resolves them: whitespace, continuation lines, drop-ins, aliases and
specifiers such as `OnFailure=%p-handler.service`. Don't grep unit files
for dependencies instead; only systemd's parser gets all of that right.
It prints each unit that can start this one and exits 1; exits 0 when
none can; and exits 2, with an `unchecked:` line for each gap, when any
directory, link or query failed or a unit didn't load. Exit 2 means the
check isn't finished. Then the cases it can't answer:

- instances no unit names: `unit-starters` asks about each template
  (`NAME@.service`) through a stand-in instance with a new random name
  each run (`NAME@closeoutprobe…`), which gets the template's file,
  drop-ins and links, and it follows every concrete instance that a
  resolved dependency names (`Wants=worker@blue.service`). A dependency
  built from the instance name (`%i`, `%N`, …) differs per instance, so
  when one could name the unit for some instance (a socket's
  per-connection instance, one a script starts), it reports that as
  `unchecked:` rather than guess;
- D-Bus activation: ask the session bus which names it can start
  (`busctl --user list --activatable`); that list is the authority, not
  any set of directories. For each activatable name other than
  `org.freedesktop.DBus`, find the descriptor that defines it (a
  `.service` file whose `Name=` is that name) among the bus's activation
  directories: `$XDG_RUNTIME_DIR/dbus-1/services`,
  `${XDG_DATA_HOME:-~/.local/share}/dbus-1/services`, `dbus-1/services`
  under each `${XDG_DATA_DIRS:-/usr/local/share:/usr/share}` entry, and
  every `<servicedir>` in the bus configuration (`session.conf`,
  `session.d/` and `session-local.conf` under `/usr/share/dbus-1` and
  `/etc/dbus-1`). It starts the unit if its `SystemdService=` names it,
  or if its `Exec=` command does (`systemctl --user start UNIT`, a
  script that does, or the matched file itself). If the bus can't be
  reached, an activatable name's descriptor can't be found or read, or
  you can't tell what its `Exec=` runs, ask;
- a command that starts it by name (`systemctl --user start`,
  `systemd-run`) wherever commands run on their own: `grep -RlF BASE`,
  BASE being the unit's name without its suffix and `@instance`, over
  the unit directories that exist, the crontab and `at` queue, the D-Bus
  descriptors above, XDG autostart entries (`~/.config/autostart`,
  `/etc/xdg/autostart`) and shell startup files (`~/.profile`,
  `~/.bashrc`, `~/.bash_profile`, `~/.zshrc`, `/etc/profile.d`). The
  same places count for a matched script that is run directly.

A reference you can't resolve (a name a script builds when it runs, a
generator, a command whose effect you can't tell), or anything else
that runs commands on its own that you haven't ruled out, counts as one
that can start it. Any error from these commands means the check isn't
finished.

Each unit you find this way is checked the same way, in turn. A unit in
`/etc/systemd/user` can run in every user's manager: check it in yours,
and treat it as active unless you can rule out the others. For a
script, find what runs it in the same places (a crontab line, an `at`
job, a unit, a D-Bus `Exec=`, an autostart entry, a shell startup file),
and check a unit that runs it as above. Only when none of these can
start it, or the file is plain documentation, can it not post: ack it
yourself and give that evidence (the commands and what they showed)
under **Wake-ups kept** in the debrief, marked "inactive". If you
couldn't finish any of these checks, it is not shown inactive: ask.
Ending or editing it is still the user's call. Ask the user about every
sender that is active, or that you couldn't settle either way, and say
what you found in the question.

For each one, offer:

- **keep it**: snooze the thread instead of settling it, until the time
  the user wants to see what the wake-up brought, at or after it fires
  (T3's `t3_thread_organize` with `snooze` and `snoozedUntil`), or leave
  it unsettled. Settling and keeping don't mix: the next post un-settles
  the thread anyway (see below).
- **move it**: a scheduled task whose prompt stands on its own can run in
  a new thread per run (`schedule_task` with its `scheduledTaskId` and
  `bindToCurrentThread: false`); a follow can go to another inbox
  (`engine task follow ID --inbox URL --by ACTOR`, then `engine task
  unfollow` here); a cron sender can point at another thread, such as a
  desk thread.
- **stop it**: `engine task unfollow ID --by ACTOR --inbox INBOX` (the WAKE
  line gives the exact command), `delete_scheduled_task` or
  `enabled: false`, remove the cron line, `unwatch_pull_request`,
  `task_cancel`.

**What settling and snoozing do to a scheduled task** (tested on T3
0.1.13 at 2026-12-04T23:38Z, with a throwaway thread and a `once` task
each; the snooze ran to 2026-12-05T12:00Z):

- **Settled thread:** the task still fires on time and the run happens.
  The run **un-settles** the thread: T3 clears `settledOverride` and sets
  `unsettledAt` to the run's start, so it is back in the active list.
- **Snoozed thread:** the task still fires on time and the run happens.
  The thread **stays snoozed**, `snoozedUntil` unchanged, and comes back
  with the result when the snooze ends.
- A fired `once` task deletes itself; only the run remains.

So for a wake-up the user keeps, snooze rather than settle. An inbox post
(Engine follow, cron sender) is a run of the thread's inbox, a webhook
scheduled task, and should behave the same way. That case was not tested
separately.

List them in the same NEEDS YOU report, for example:

```
5. Engine follow of task 317c5f90 (landed, done, …) — it will wake this thread when the task lands.
   Keep (leave unsettled / snooze) / move to another inbox / unfollow?
6. T3 scheduled task "OC pre-upgrade backup" (once at 2026-12-11 09:00 UTC), bound to this thread.
   Keep and snooze until then / move to a new thread per run / delete?
```

Act on each answer, then run the checker again. Ack each wake-up the user
keeps, by the key `--json` shows (`follow:ID`, `schedule:ID`,
`prwatch:OWNER/REPO#NUMBER` (12 hex digits instead when those fields are
odd), `crontab:HASH`, `file:PATH:HASH`, `at:0000000007`, `unchecked:SOURCE`; an
id prefix such as `follow:317c5f90` or a glob such as `follow:*` works,
except that a `prwatch:` ack must be the whole key or a glob such as
`prwatch:yair/skills#*`, since `#12` is a prefix of `#123`),
and put it in the debrief. A file with several matching lines, such as two
jobs in one `/etc/cron.d` file, gives one item per line. HASH is 12 hex
digits of a sha256 over the line and the `NAME=value` assignments above
it (a crontab's environment). So the key stays with the job when other
jobs are removed, the same line under another environment is another
job, and no key holds any of the line's text. Byte-identical copies of a
job are one item that says how many copies there are; whichever copy is
kept, its ack holds. The same ack would also hold both copies, so when the
user keeps one and stops the rest, run the checker again without that ack,
see that the item now says one copy, and only then ack it. `at` job ids are
zero-padded so no key is a prefix of another.

Repeat any PARKED lines at the end of the report, in one line each. They
are not questions, only reminders.

When the user decides to leave something open, record it with an ack
(`closeout check --ack PATH-or-ID-or-GLOB`, repeatable). The debrief
must state each ack's reason. Acks hold only for that run; nothing is
stored.

## 5. Debrief: the final act

Only when `closeout check [--ack …]` exits 0 and the sweep has nothing
unresolved. Look for an earlier debrief of this session first:
`brain search "<session id>"`. If one exists, supersede it.

```
brain remember --kind debrief --project <project slug> \
  --title "Debrief: <what the session was for> (<harness> <full session id>)" \
  --tags "debrief,closeout,session:<session id>" --entity-refs "<repo/genius slugs>" \
  --body "<body>"
```

The body is plain prose under these headings, each short:

- **Goal**: what the user asked for, in a sentence or two.
- **Outcome**: what changed and where it stands. Name MR ids, task
  ids, commits, and whether the change is deployed.
- **Filed for later**: Engine tasks and brain todos created, with ids.
- **Learned**: brain entries written, with ids.
- **Left open deliberately**: each acked item, why, and who owns it now,
  plus the PARKED files still present.
- **Wake-ups kept**: each automation that can still post into the
  thread, when it fires, what the user chose (left unsettled, or snoozed
  until when), and what was moved or stopped instead; each PR watch
  the user let settling end; plus each file match you acked as
  inactive, with the evidence.
- **Session**: harness, full session id (never shortened), T3 thread title, transcript path.

Show the user the same debrief, then end with one line: *Debrief filed
(brain <id>). Safe to settle.* When the user kept a wake-up, say what
to do instead of settling, for example *Debrief filed (brain <id>).
Snooze until 2026-12-11 09:00 rather than settling: a scheduled task
wakes this thread then.*

If the session goes on afterwards, run closeout again at its new end.
The new debrief supersedes this one.
