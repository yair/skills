---
name: notify-jay
description: >
  The one way for any script, job, unit or genius to notify Yair, on every host: the
  fleet's notifier, `notify-jay` (mail, Telegram when urgent, a quiet ping, a queue
  while offline, at most one notice per problem per window). Use when a script, cron
  job or systemd unit should report its failure, when about to call sendmail, curl
  smtp://, the Telegram API or notify-send to reach Yair, when adding
  `OnFailure=notify-jay@%n.service`,
  when asked to "mail me if this breaks" or "alert me when this job fails",
  when a notice is noisy, unclear, duplicated or missing, or when a host admin
  installs, updates or adopts notify-jay in place of the host's own copy
  (references/adopt.md). Not for an answer in a T3 or Buzz thread, where Yair
  already reads.
---

# notify-jay: tell Yair, once, in words that can be acted on

One script, the same on every host. What differs per host (sender address,
mail server, Telegram bot) is in `/etc/notify-jay/notify-jay.conf`.

**Everything that notifies Yair goes through it:** every script, cron job, unit and
genius (Yair, 2026-12-23). Do not send mail or Telegram yourself, raise a popup, or
write another wrapper. The channels behind notify-jay will change, and then whatever
goes around it stops being heard. If it cannot do what you need, say so to
flea-admin, who keeps this skill, and it gets added here.

- **What Engine already tells Yair** (a verdict to give, a task that needs a human)
  needs no second notice.
- **What watches the notifier's own path**, such as the mail server, needs one other
  channel as well. Keep that to the one job, and write down why.

**First see which one this host has:** `head -1 "$(command -v notify-jay)"`.

- `python3`: this one. `notify-jay --check` shows the channels and what is queued
  for your account, and sends nothing.
- `bash`: the host's own older copy. The copies differ: `notify-jay "subject"
  "body"`, piped bodies, `--every` with `--key` and `OnFailure=` work on all of
  them, nothing else here is certain. **Some mail `--check` or `--help` as a
  message.** The host's admin can adopt the kit.
- Nothing: this host has no notifier yet. Same answer.

## Report a failing unit

One line in `[Unit]`, the same for system and user units:

    OnFailure=notify-jay@%n.service

For a unit someone else owns, put it in a drop-in,
`<unit>.d/notify-jay.conf`. The notice holds the journal of the failed run
only, and the same unit reports at most once in six hours.

- With `Restart=`, the first failure already reports, even if the restart then
  works. To hear only when systemd gives up, add `RestartMode=direct` (systemd
  254 or newer; Debian 12 has 252).
- A script that catches its own error and exits 0 never reports.

## Report from a script

    notify-jay "subject" "body"
    out=$(some_command 2>&1) || notify-jay "nightly export failed" "$out"
    notify-jay --every 86400 --key disk-full "Disk 92% full on /srv" "$details"

- **Anything that can happen again needs `--every SECONDS --key KEY`.** The rest
  are journalled and counted in the next notice.
- **`--urgent` is for what cannot wait until Yair next looks at mail**: data at
  risk, a dying disk, the house without power. It also goes to Telegram, with
  sound, if the host has a bot. If in doubt, it is not urgent.
- **`--ping` only says "look now"**, for something Yair can read elsewhere anyway:
  one message on the phone without sound, now or never. It is not mailed, not queued,
  and lost if it cannot be sent, so never use it for a failure, and not together with
  `--urgent`, which it overrules. Engine's "verdict to give" is the example. If several
  hosts could send it, set `NOTIFY_JAY_STRICT=1`: exit 1 means that this host cannot
  confirm it, and another may send it. Rarely it arrived all the same, and then comes
  twice. Exit 2 means that your own `--every` held it back.
- `--ping --sound` is the same with a sound. Only where Yair asked for one: bakkies'
  "a phone joined the tailnet" is the example.
- Before relying on `--ping`, look for the line `ping: ready` in `notify-jay --check`,
  run as the account that will notify. A host without a bot does not say it, nor does
  an older notify-jay, which would mail "--ping" as a subject.
- `--from NAME` puts `[NAME]` before the subject instead of the host. For a source that
  Yair knows by name, such as Engine or fizik. **On the phone, a source with a bot of its
  own arrives in that bot's chat, from whichever host; everything else arrives in the
  chat of the host that sent it** (Yair, 2026-12-28). Only Engine and NetAlertX have their
  own. A bot for another source is Yair's decision; its admin then adds one line to the settings.
- With no body, give it `</dev/null`: if stdin is a pipe that stays open, it waits for
  the end.
- **It never fails its caller:** exit 0 whatever happens, at most about 16
  seconds after any piped input ends. What cannot be sent now is sent later,
  for accounts that have the flush timer (`--check` says "last flush") and can
  write their state directory. Otherwise it stays in the journal.
- A caller that keeps its own record and retries until the mail is out sets
  `NOTIFY_JAY_STRICT=1`: exit 1 when the mail was not sent, and then nothing is
  queued and Telegram does not stand in. A throttled notice exits 0. With `--urgent`
  it is still about the mail: exit 0 does not say that the phone rang.
- Never put a secret in a notice. It is mailed and stays in the journal.

`notify-jay --help` has the rest.

## Write it for a person

Yair reads it on a phone, without your context. The subject says what is wrong,
the body what it affects and what to do or where to look.

| Instead of | Write |
|---|---|
| `backup.sh exited 2` | `Backup of golem failed: the 6 TB drive is not mounted` |
| a JSON blob or stack trace | two plain sentences, then a trimmed excerpt |
| `ERROR in check` | `Certificate for buzz.albanialink.com expires in 6 days`, and the command that renews it |

Do not send good news, unless Yair asked for it. Before adding a notice, ask
what Yair would do on getting it. If the answer is "nothing", log it instead.

## When something is off

- **Nothing arrived.** `sudo journalctl -t notify-jay` (root's notices) or
  `journalctl --user -t notify-jay` (yours): every notice is there, with why it
  was not sent. A service account's are in the system journal too. Then
  `notify-jay --check`, as the account that notified.
- **It was throttled after a test.** Delete the stamp: `unit-NAME` in
  `/var/lib/notify-jay`, or `user-ACCOUNT-unit-NAME` in
  `~/.local/state/notify-jay`.
- **The mail server refused the password.** That account's mail rests for a week,
  or until the password file changes if that is sooner. An account that cannot write
  its state directory tries again with every notice, so tell the host's admin now. Do
  not try passwords by hand: a mail server bans an address after a few refusals.
- **The script itself is wrong or lacks something.** Change it here, in
  yair/skills, never on the host. Hosts with updates on get it within about a
  day.

## For host admins

`references/adopt.md`: replacing the host's own copy, step by step, and undoing
it. `host/` is the kit.
