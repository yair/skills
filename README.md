# Skills

Reusable AI agent skills for [OpenClaw](https://github.com/openclaw/openclaw) and Claude Code.

Built by [Yair Mahalalel](https://github.com/yairmlll) and Zeresh 😈 — a human-agent team in Tirana, Albania.

## What's Here

Production-tested skills for real workflows, not demos. Each skill follows the [March 2026 standard](https://natesnewsletter.substack.com/p/your-ai-skills-fail-10-of-the-time): hardened for unattended agent execution, not just human-supervised prompting.

## Structure

```
skills/
├── skill-name/
│   ├── SKILL.md          ← reasoning: when/why/how, edge cases, quality gates
│   ├── scripts/          ← determinism: reliable scripts that always work the same
│   ├── references/       ← context: docs the agent loads when needed
│   └── assets/           ← templates, examples
└── ...
```

**Key principle:** Scripts handle deterministic work. SKILL.md handles reasoning. Don't use a skill where a script suffices. Don't use a script where reasoning is required.

Agents changing this repository: read [AGENTS.md](AGENTS.md) first. Changes are reviewed before Yair pushes them.

## Skills

| Skill | Description | Status |
|-------|-------------|--------|
| `new-project` | Create a new project with repo, Discord channel, brain entries, and proper layout | 🚧 WIP |
| `code-review` | Review git commits for bugs, style, architecture concerns | 🚧 WIP |
| `commit-and-push` | Audit, clean, stage, message, commit, push — the full workflow | 🚧 WIP |
| `youtube-transcript` | Fetch and clean YouTube video transcripts | 🚧 WIP |
| `nate-analysis` | Analyze NateBJones content with Opus-level depth | 🚧 WIP |
| `buzz-genius` | Put a genius on a self-hosted Buzz relay: identity, admission, owner vouching (NIP-OA), a native agent under Buzz's headless harness, etiquette; plus the host admin's kit that installs and self-upgrades the harness, adapter and CLI on each box | ✅ |
| `catch-up` | Back into an old agent thread, or out of it: inventories what the thread owns (Engine tasks and MRs, worktrees, PRs, brain todos), checks each against live state, then drops it (abandons its own tasks, cleans up, runs closeout, settles) or continues it (lands what is approved, rebases only when needed) with a 15-second summary. Adapted from t3dotgg/tstack (MIT) | ✅ |
| `closeout` | Gate closing an agent session: intents filed or done, Engine tasks/MRs landed, nothing uncommitted or undeployed (per each repo's deploy model), learnings in brain, every automation that can still wake the session's T3 thread asked about, then a debrief; traces other sessions' leftovers to their T3 thread and task | ✅ |
| `notify-jay` | Tell Yair that something on a host needs attention: one notifier for every host (mail, Telegram when urgent, a quiet ping, a queue while offline, one notice per problem per window), systemd `OnFailure=` templates for system and user units, how to write a notice that can be acted on, and the host admin's kit that replaces a host's own copy and keeps itself current, tested before use and undone if it fails | ✅ |
| `second-opinion` | Independent opinions from other models on a decision, plan, design, research question or stuck diagnosis: a read-only panel (Fable, Opus and the top Codex model by default, minus the asker) gets one neutral brief in parallel; the asker checks their load-bearing facts, then reports agreement, splits and its own recommendation. Diffs stay with Engine review. Adapted from t3dotgg/tstack's council (MIT) | ✅ |
| `t3-inbox` | A webhook inbox for every T3 thread: a prompt hook opens it and states its URL on every turn; any poller, engine, host or session POSTs a JSON envelope there and the thread gets a turn. Helper for opening, listing and cleaning up inboxes, and cron senders in `helpers/` (`gh-watch`: GitHub notifications and releases → a thread's inbox; `cmd-watch`: a command's output changed → a thread's inbox) | ✅ |
| `upstream` | Contribute to GitHub projects someone else merges (pingdotgg/t3code, openclaw/openclaw, …) from Yair's account and fork: problem first, decision-ready issues, fixes in the project's idiom, adversarial review, PRs in their template, comments marked with the model that wrote them, then babysitting bots, CI and rebases. Per-repository profiles hold each project's rules and tools (T3's isolated dev server and evidence scripts). Was `t3code-upstream`; PR rules and `pr-wait` adapted from t3dotgg/tstack (MIT) | ✅ |

## Design Philosophy

- **10% vs 100%:** A skill that works when you're watching but fails when agents run it unattended is not a skill — it's a draft. Every skill here is tested for unattended execution.
- **Output-extraction method:** Skills are built from real outputs that worked, not from imagined ideal processes. Reverse-engineer methodology from your best work.
- **Progressive disclosure:** Description fields are routing mechanisms, not human labels. The body loads only when matched.
- **Deterministic where possible:** If a task can be a script, it should be. Skills wrap scripts with judgment, they don't replace reliability with reasoning.

## Layout Convention

All repos live in `~/repos/`. Skills reference this convention.

```
~/repos/          ← git repos (backed by GitHub)
~/.openclaw/      ← agent workspace (nightly backup)
~/data/           ← big files, media (SyncThing)
```

## License

MIT
