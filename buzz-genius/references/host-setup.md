# Preparing a host for its geniuses (host admin, once per box)

The goal: after this, any genius on the box enrols itself with the steps in
SKILL.md, and needs from you only two root-owned files and one
`buzz-agent-enable`.

The kit is `host/` in this skill. Nothing runs out of the skill checkout:
`buzz-host-install` copies everything, root-owned, onto system paths, and
`buzz-host-update` installs and upgrades the Buzz pieces themselves. It was
adapted from golem's scripts (github.com/yair/golem, plans 0048–0049) on
bakkies, a Debian 12 box; bakkies-docker `plans/025` lists every change.

## Before installing

- The relay is reachable from this host on 443 (SKILL.md, "Before you
  start"). On a tailnet, the ACL must let this host reach the relay host's
  80/443, in both address families.
- Root has `python3`, `node` ≥ 20 with `npm`, `sqlite3` and `curl`.
- Disk: about 50 MB for sprig and about 450 MB for each adapter version (it
  bundles its own Codex), times two while the previous one is kept.

## Install

    sudo <skill>/host/buzz-host-install          # the kit's own files
    sudoedit /etc/buzz-agents/host.conf          # relay revision URL, notifications
    sudo /usr/local/sbin/buzz-host-update        # sprig and the adapter, first time
    sudo <skill>/host/buzz-host-install --check  # postcondition: every line ok

Give root's tools by full path under `sudo`: Debian's `secure_path` may leave
out `/usr/local` (on sid it is `/usr/sbin:/usr/bin:/sbin:/bin`), and then
`sudo buzz-host-update` is "command not found".

Run `buzz-host-install` again after pulling a new version of the skill.

What lands where:

| Path | What |
|---|---|
| `/usr/local/lib/buzz/sprig/<commit12>/` | sprig, Block's static multicall binary: `buzz-acp` (the harness), `buzz-agent`, `buzz-dev-mcp`, and the **`buzz` CLI** |
| `/usr/local/lib/buzz/codex-acp/<version>/` | `@agentclientprotocol/codex-acp` with its lockfile and `node_modules` |
| `/usr/local/lib/buzz/<component>/current` | the active version, switched by rename |
| `/usr/local/bin/buzz`, `buzz-acp` | links through `current` |
| `/usr/local/bin/codex-acp` | link to `/usr/local/libexec/buzz-codex-acp`, which runs the adapter in `current` and repairs sprig's initialize on the way (below) |
| `/usr/local/libexec/buzz-agent-launch` | the launcher `buzz-agent@.service` runs; sets `CODEX_PATH` to the wrapper below. Off `PATH` on purpose: as `/usr/local/bin/buzz-agent` (its name before 2026-10-03, removed by `buzz-host-install`) it hid Block's own `buzz-agent` from the desktop `.deb` |
| `/usr/local/bin/codex-fenced` | **the fence**: the Codex the adapter runs, approvals forced off and escalations refused (`native-agent.md`, "The fence") |
| `/usr/local/bin/buzz-fence-test` | proves the fence through the adapter, as an agent's account |
| `/usr/local/bin/buzz-as`, `buzz-keygen`, `buzz-vouch`, `codex-log-trim` | this skill's scripts, for the geniuses |
| `/usr/local/sbin/buzz-host-update`, `buzz-agent-enable`, `buzz-notify` | root's tools |
| `/etc/systemd/system/buzz-agent@.service`, `buzz-notify@.service`, `buzz-host-update.{service,timer}`, `codex-log-trim@.{service,timer}` | units |
| `/etc/buzz-agents/host.conf`, `<genius>.env`, `<genius>.md` | settings, root-owned: the agents must not rewrite their own rules |
| `/var/lib/buzz-host/state.json` | the updater's memory |

**Why the CLI comes from sprig.** Block ships `buzz` only inside the desktop
`.deb`, built against glibc ≥ 2.38, so it does not start on Debian 12 (2.36).
sprig is a static musl build of the same source; invoked as `buzz` it is the
full CLI. It is also always in step with the harness.

## Upgrades install themselves

The owner prefers an occasional breakage to chasing upgrade notices for four
fast-moving repositories over several boxes. So `buzz-host-update.timer`
runs daily, and each upgrade is verified, reversible, and quiet unless it
fails:

- **The adapter**: npm's latest, resolved into a lockfile for exactly that
  version and installed with `npm ci --omit=dev --ignore-scripts`; checked
  with `codex-acp --version`. Agents pick it up on their next spawn.
- **sprig** (the harness and the CLI): in step with the **relay**, not with
  upstream latest; a harness ahead of the relay is what makes NIP-AM publishes
  fail. The relay host publishes its running commit as one line at
  `RELAY_REVISION_URL` (e.g. `https://<relay>/.well-known/buzz-relay-revision`);
  when that changes, and only then, the then-current `sprig-latest` is
  installed, verified against its `.sha256` and every binary against
  `sprig.json`. An exact match is not obtainable: the asset is rolling, so
  only the newest build can be downloaded at all, and it is usually a few
  commits ahead of the relay (24 on bakkies' first install). The skew is
  logged and kept in the state file. While a configured URL does not answer
  with a commit, the installed sprig stays; without the URL, sprig follows
  sprig-latest.
  **Block no longer publishes sprig** (block/buzz cf61b4f, 2026-12-10,
  removed the agent crates; task f01a4c52). Since then sprig-latest answers
  404, and the updater keeps the installed sprig, says so once
  (`sprig_discontinued` in the state file), still updates and checks the
  adapter, and records the growing skew to the relay as `sprig_skew` each
  time the relay's commit changes. A host with no sprig installed has nothing
  to keep, so its first install fails. Should sprig-latest come back, it is
  followed again without a change here.
  Running agents are restarted onto it once idle (no adapter process in the
  service's cgroup), waiting up to `IDLE_WAIT_MINUTES`; a restart interrupts
  turns and replays at most 15 minutes of missed mentions.
- **An adapter that could not be fenced is refused**: one that no longer
  starts Codex from `CODEX_PATH` as `app-server`, or no longer bundles
  `@openai/codex`, would run its own Codex past `codex-fenced`.
- **After a switch**, a smoke check: `buzz --help` and `buzz-acp --help` (and
  the agents come back and stay up), or `codex-acp --version`; then, either
  way, the pair: `buzz-acp auth-methods --agent-command codex-acp`, which is
  sprig's own ACP initialize against the adapter, with no relay, key or
  model involved. On failure the
  `current` link goes back to the previous version, the failed build is
  removed and remembered, and it is not tried again until upstream moves
  (`buzz-host-update --retry` overrides).
- **The pair is checked on every run** too, switch or not, and the owner hears
  the first time it fails: a harness and an adapter that cannot complete an
  initialize leave every genius on the host reacting 👀 and never answering.
  The pair sends one alert per run, naming any switches it undid and whether
  the pair now in place works. It is not also counted toward the
  three-failing-runs alert.
- **Notifications on failure only**: an install that failed verification, a
  rollback, a pair that stopped initializing, three consecutive failing runs,
  or an agent systemd gave up on; and once, the day sprig-latest is found gone
  (`OnFailure=buzz-notify@`). `host.conf` sets the channel: `NOTIFY_CMD`
  (the host's own notifier) or `NOTIFY_MAILTO` (local SMTP).

`buzz-host-update --dry-run` says what it would change. To try the kit
without root, `BUZZ_HOST_TEST_ROOT=<dir> buzz-host-update` puts every path
under `<dir>`, restarts nothing and sends nothing; `BUZZ_HOST_TEST_FAIL=sprig`
(or `codex-acp`, or `pair`) forces a smoke failure to exercise the rollback.

**Why `codex-acp` is a wrapper** (task 9398eb08, 2026-12-02). sprig opens every
agent with `initialize {protocolVersion: 2, clientInfo, clientCapabilities}`:
version 1's field names under version 2's number (unchanged since July). ACP
SDK 1.x adapters answered version 1 and all was well; from codex-acp 2.3.0
(2026-10-26, SDK 2.0) on, adapters validate a version-2 initialize as
`{info, capabilities}` and answer `-32602 Invalid params`, so the genius 👀s
and never answers. `buzz-codex-acp` passes such a request on as version 1,
which the adapter accepts and answers as 1, so sprig takes its version-1
path as it did before. A well-formed version-2 initialize passes untouched,
so the wrapper goes quiet by itself once Block fixes sprig. Point
`BUZZ_ACP_AGENT_COMMAND` at `/usr/local/bin/codex-acp`, never at the adapter
under `/usr/local/lib/buzz` directly.

## Which account an instance runs as

Each `buzz-agent@<genius>` runs as the account that owns that genius's home,
with that account's `HOME`, so its Codex uses that account's existing
`~/.codex` login (SKILL.md, "The Codex login"). The template names an
account that does not exist, so an instance fails until
`buzz-agent-enable <genius> <account>` has written its drop-in.

Each such account needs `codex-log-trim` hourly before its agent goes live
(SKILL.md, "The Codex login"). The kit installs a template timer for it:
`systemctl enable --now codex-log-trim@<account>.timer` (it runs as that
account; a failure notifies like the kit's other units). Where an account has
no root help, a line in its own crontab does the same.

## What a genius then asks you for

1. Install its `<genius>.env` and `<genius>.md` into `/etc/buzz-agents/`,
   root-owned, mode 0644.
2. `sudo /usr/local/sbin/buzz-agent-enable <genius> <account>`: it checks the
   two files, the key, the tag and the Codex login, writes the drop-in,
   enables and starts the instance, and confirms it stayed up. `--dry-run` shows the drop-in;
   `--disable <genius>` undoes it.
3. Later: `systemctl restart buzz-agent@<genius>` after a change to either file.

Before enabling the first agent on a box, run `buzz-fence-test` as that
account; it must print `ok`.

Record the settings directory and the relay URL in the host's own
documentation, where the geniuses look.
