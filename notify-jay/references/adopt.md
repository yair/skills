# Adopting notify-jay on a host

For the admin of a host, once. After this the host has no notifier of its own:
the script, the unit templates and the timers come from the kit in `host/` and
are kept current by it. Yours are the settings, the secrets, and the list of what
reports.

Callers keep working as they are: the command line, exit codes, throttle stamps
and unit names are those of the older copies.

## What changes for a host with an older copy

- One Python script in place of the bash script, the `*-sendmail` it called and
  the journal filter for user units.
- A notice about a unit has the failed run's journal only, not the last 80 lines
  of the unit. In a user unit's notice a line marked `?` is probably, not certainly,
  the unit's: the journal can lose the name of a process that has just exited.
- A notice that cannot be sent is queued and sent later. So a unit that fails at
  boot, before there is DNS, can use `OnFailure=` like any other.
- A failed send does not use up the throttle window. `--help` prints help.
- The mail server's certificate is checked. The older senders did not.
- After a refused password, that account sends no mail for a week, or until the
  password file changes if that is sooner. Then it tries once more. An account that
  cannot write its state directory cannot remember a refusal: it tries the password
  again with every notice, and mail servers ban a host for that. So replace a
  refused password at once.
- `--urgent` and `--ping`, and Telegram if the host has a bot.

## 1. List what notifies today

Start with what has notified. It is the most honest list of callers, and shows how
often the old sender failed. Each account has its own journal:

    sudo journalctl -t notify-jay --since -180d -o cat
    journalctl --user -t notify-jay --since -180d -o cat

Then what would: every loaded unit that opted in, and the same with `--user`:

    systemctl show '*' -p Id -p OnFailure | grep -B1 'OnFailure=.*notify'

Then the host's repository, and the host, for what is in no repository:

    grep -rnE 'notify-jay|[a-z]+-sendmail|user-unit-tail|[a-z]+-telegram' . --exclude-dir=.git
    sudo grep -rlE 'notify-jay|NOTIFY_CMD' /etc /var/spool/cron /usr/local ~/.config/systemd ~/.local/bin 2>/dev/null

And what sends mail, Telegram or a popup without any notifier. Most of it is "to move":

    DIRECT='smtps?://|--mail-rcpt|smtplib|sendmail|\bmail -s|api\.telegram\.org|alert_main|[a-z]+-telegram|notify-send'
    grep -rnE "$DIRECT" . --exclude-dir=.git
    sudo grep -rlE "$DIRECT" /etc/cron* /etc/systemd /var/spool/cron /usr/local 2>/dev/null
    grep -rlE "$DIRECT" ~/.config/systemd ~/.local/bin ~/bin 2>/dev/null

Two callers come from shared repositories, so expect them on any host: the dotfiles'
`chezmoi-autoupdate-notify`, and the Buzz host kit's `NOTIFY_CMD`, which pipes the
body in and also runs as an ordinary account from a system service.

Sort each into **stays** (calls `notify-jay`, or uses `OnFailure=`), **goes** (the
copy, its sender, its templates, and their lines in your deployer and tests),
or **to move** (what reaches Yair another way: by mail, Telegram or popup of its
own). An installer that also wires units, smartd or cron loses only the kit's files,
not those duties. A deployer may install a template through a wildcard: check that
too.

What is "to move" need not move on the same day, but list it in the host's
documentation with the reason it is still there. The reasons that hold: it watches
notify-jay's own path, or notify-jay lacks something (then say what, to flea-admin).

Look hard at:

- **Accounts other than root and yours**, such as the UPS daemon's. Each must be
  able to read the secrets, or its notices are only journalled. A service account
  has no systemd of its own, so no flush timer: what it cannot send at once stays in
  the journal, as before.
- **Sandboxed units.** With no writable state (`ProtectSystem=strict`,
  `DynamicUser=`) there is no throttle and no queue, but the notice is sent.
  `RestrictAddressFamilies=` must allow `AF_UNIX`, `AF_INET` and `AF_INET6`.
- **Callers that also send Telegram themselves, or are meant to be mail only.**
  If the host has any, either give the kit no bot or set
  `TELEGRAM_STANDS_IN=no`, or a failed mail becomes two messages.
- **Other uses of the old sender**, for HTML or other recipients.
- **Your tests and checks** that run the script with `bash`, check it with
  `bash -n`, run it from the repository, or list it for drift. The script writes to
  the journal's socket itself, so a stubbed `logger` no longer keeps a test out of the
  journal: set `NOTIFY_JAY_JOURNAL=/nonexistent` there. `NOTIFY_JAY_SENDER=PROGRAM`
  replaces the real channels, with `--subject SUBJECT` and the body piped in, and
  `NOTIFY_JAY_KIND` set to `notice`, `urgent`, `ping` or `ping-sound`.
- **A service account that reaches notify-jay through sudo**, such as the UPS daemon's.
  sudo drops the environment, so a recorder does not work there. This proves the way
  without sending anything:
  `sudo -u ACCOUNT sudo -n -u OWNER /usr/local/bin/notify-jay --check`. The sudoers rule
  must allow it.

## 2. Write the settings

`/etc/notify-jay/notify-jay.conf`, 0644 root, from your own repository; start
from `host/notify-jay.conf.example`. Take the addresses and the server from the
old sender, and point `SMTP_PASSWORD_FILE` at the password file it uses: nothing
has to move. Two kinds of host:

- **Mail through another host:** `SMTP_HOST`, `SMTP_PASSWORD_FILE`, and
  `SMTP_TLS_NAME`, the name on that server's certificate.
- **The host is the mail server:** only `MAIL_FROM` and `MAIL_TO`.

**Bots.** The host's own bot is only the host's: do not give it one that another host or
Engine uses, or messages arrive in the wrong chat. A host whose Engine sends pings also
gets Engine's bot, as `TELEGRAM_TOKEN_FILE.engine`; the chat id is the same. `--check`
then says `telegram from engine: its own bot`. If that token cannot be read, the host's
bot sends the message, and `--check` reports it.

A notifier older than version 3 does not know that line: it reports it as a problem and
uses the host's bot. So update first (`sudo /usr/local/sbin/notify-jay-kit update`).

Secrets are root's, mode 0640, with a group or an ACL for the accounts that may
notify, in a directory those can pass through (0711). They are never in Git,
argv, Engine or chat.

## 3. Try it beside the old copy

This replaces nothing. `SKILLS` is this host's clone of yair/skills, up to date. It is
used again in step 4:

    SKILLS=~/w/skills
    cd "$SKILLS/notify-jay"
    /usr/bin/python3 -B tests/test_notify_jay.py --parallel    # all pass; not as root
    sudo install -m 0755 host/root/usr/local/bin/notify-jay /usr/local/bin/notify-jay-new
    notify-jay-new --check
    sudo /usr/local/bin/notify-jay-new --check
    sudo -u ACCOUNT /usr/local/bin/notify-jay-new --check       # each other one that notifies
    notify-jay-new --check --connect        # the server's certificate; never logs in

Every `--check` must say "mail: ready". (An account that never notifies may say "not
usable": leave it so, rather than show it the secrets.) Only then send one real mail:

    NOTIFY_JAY_STRICT=1 notify-jay-new "test of the new notify-jay" "Nothing is wrong."; echo $?

It must print 0. If not, stop and read `journalctl --user -t notify-jay -n 5`.
**If the login was refused, do not try again** before you know why: the mail
server bans the host after a few refusals.

Then, with your own account:

- Your callers' own tests against `notify-jay-new`, run directly, not through `bash`.
- The forms in which callers call it, with `NOTIFY_JAY_SENDER` set to a program that
  only records. **Never with `sudo`: root ignores those settings, and sends a real
  mail.** It says so when that happens. For a caller that must run as root, replace the
  notifier through the caller's own variable, if it has one.
- One caller with a time limit of its own, under that limit, against a server that does
  not answer: `NOTIFY_JAY_CONF` naming a copy of the settings with
  `SMTP_HOST=10.255.255.1` and a password file with nothing real in it.
- One sandboxed caller in its real sandbox, for example with a drop-in for a single
  run. If the host has none, `systemd-run` with `-p ProtectSystem=strict` will do. This
  sends a real mail.

Report what broke, what the old copy did that this does not, and which mails were only
tests. Afterwards:
`sudo rm /usr/local/bin/notify-jay-new`.

## 4. Switch

First take the kit's files (the paths under `host/root/`) out of your deployer
and its drift check, or the two will undo each other; keep your `OnFailure=`
drop-ins. Add `sudo /usr/local/sbin/notify-jay-kit check` to the drift check. From
the switch until that change has landed, do not run the deployer from your main
checkout: it still has the old copy and would put it back over the kit's. Then:

    sudo apt install git openssl curl
    cd "$(mktemp -d)" &&
    curl -fsSLO https://raw.githubusercontent.com/yair/skills/main/notify-jay/host/root/usr/local/sbin/notify-jay-kit &&
    python3 -I notify-jay-kit --help &&
    sudo install -D -m 0755 notify-jay-kit /usr/local/sbin/notify-jay-kit &&
    sudo /usr/local/sbin/notify-jay-kit install &&
    sudo /usr/local/sbin/notify-jay-kit check

`install` takes half a minute: it runs the tests first. It keeps what it replaces.
If it fails, the old copy is back in place. It turns on the flush timers, root's
and every account's, and the daily update.

Give the host's agents the skill too, or they will not know how to use it (not
needed where something on the host already links all skills):

    ln -s "$SKILLS/notify-jay" ~/.claude/skills/notify-jay
    ln -s "$SKILLS/notify-jay" ~/.codex/skills/notify-jay

**Leave the old sender and helpers where they are for now** (`*-sendmail`,
`user-unit-tail`): the old copy cannot mail without them, and "Undoing it" brings
the old copy back. Delete them once the host has run well for some weeks and
step 1 found no other use.

## 5. Prove it

    U=notify-jay-proof-$(date +%s)
    sudo systemd-run --unit=$U -p OnFailure=notify-jay@$U.service.service /bin/false
    systemd-run --user --unit=$U -p OnFailure=notify-jay@$U.service.service /bin/false

(`.service.service` is right: the first belongs to the unit's name.) Ask Yair
whether both mails came. Then clean up:

    sudo systemctl reset-failed $U; systemctl --user reset-failed $U
    sudo rm /var/lib/notify-jay/unit-$U.service
    rm "${XDG_STATE_HOME:-$HOME/.local/state}/notify-jay/user-$(id -un)-unit-$U.service"

The most useful line of a notice is often the last one a script prints before it
exits, and the journal sometimes stores that one badly. See that it is never missing,
with the notifier's own function and without sending anything (it prints 12):

    cat >last-words.py <<'EOF'
    import importlib.machinery, importlib.util, subprocess
    loader = importlib.machinery.SourceFileLoader("nj", "/usr/local/bin/notify-jay")
    nj = importlib.util.module_from_spec(importlib.util.spec_from_loader("nj", loader))
    loader.exec_module(nj)
    good = 0
    for i in range(12):
        unit = f"last-words-{i}.service"
        subprocess.run(["systemd-run", "--quiet", "--wait", f"--unit={unit}", "sh", "-c", "echo diag; exit 3"])
        good += "]: diag\n" in nj.unit_notice(unit, False)[1]
        subprocess.run(["systemctl", "reset-failed", unit])
    print(good)
    EOF
    sudo python3 -B last-words.py; rm last-words.py

Also check `systemctl show -p OnFailure UNIT` for each unit that had opted in, and
one caller from each odd group of step 1. Write in the host's documentation what
reports, what does not, and where the settings are.

## Undoing it

    sudo /usr/local/sbin/notify-jay-kit remove

puts back the files the first install replaced, stops the updates and removes
itself. Settings, secrets and queues stay. The old copy needs its old sender: put
that back first if it is gone, and send a test afterwards. Then restore the lines
in your deployer.

## Updates

`notify-jay-update.timer` looks at `main` of yair/skills once a day, between 10:00
and 16:00. For other hours, put a drop-in in
`/etc/systemd/system/notify-jay-update.timer.d/`; the kit leaves it alone. If the kit
changed, the new version's tests run in a sandbox without network; then it is
installed and checked. If anything fails, the old version is put back and one
notice says so. No test here proves that a real mail server takes its mail, so
whoever changes the kit tries it on one host first.

A change to the kit is therefore live, as root, on every host within about a day
of landing. Treat it as a change to all of them.

    sudo /usr/local/sbin/notify-jay-kit update          # now
    sudo /usr/local/sbin/notify-jay-kit rollback        # the version before, until the kit changes
    sudo /usr/local/sbin/notify-jay-kit updates off     # hold this host

`notify-jay-kit` itself is never updated by the timer, so that what can undo a bad
version does not change with it. `update` says when there is a newer one:

    sudo /usr/local/sbin/notify-jay-kit self-update

The tests protect against mistakes, not malice: whoever can land on `main` has
root on the hosts that adopt this.

What one host needs and others do not belongs in the settings, as a new key whose
default is the old behaviour. If that does not fit, change this skill, not a copy.
