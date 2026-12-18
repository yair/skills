---
name: second-opinion
description: Ask other models for independent opinions on a decision, plan, design, research question or stuck diagnosis, then verify and weigh their answers before reporting. Runs a small read-only panel (by default Fable, Opus and the top Codex model, minus whichever one is asking) in parallel with the same neutral brief, and returns where they agree, where they split and what the asking agent recommends. Use when the user says "second opinion", "council", "ask the other models", "what would Fable/Opus/Codex say", "sanity-check this plan" or "am I missing something", or on your own before an expensive or hard-to-reverse choice when you are unsure. Not for reviewing diffs, which Engine review covers.
---

# Second opinion

Adapted from the `council` skill in [t3dotgg/tstack](https://github.com/t3dotgg/tstack)
(MIT, © 2026 Theo Browne). Council scores a pull request in rounds; this skill
asks for opinions on a question before the work, and leaves code review to Engine.

## When it pays

- A choice between designs, tools or approaches that will be expensive to undo.
- A plan before you start a large task, or a migration before you run it.
- A research question where models know different things (a library, a protocol,
  an incident pattern).
- A diagnosis that is stuck: two or more hypotheses and no cheap way to tell them apart.

Not for diffs or merge requests (`engine mr review-run` is the review), not for facts
you can check yourself in a minute, and not to outvote Yair: a panel informs a
decision; it never makes one that is his.

You may run it unasked for your own uncertainty before an expensive or
irreversible step. Say in the thread that you are doing so, and keep it to the
default panel.

## 1. Pick the panel

Read the live catalog with `orchestrator_capabilities` (don't hardcode model ids;
the catalog moves). Default panel, three opinions:

- **Fable** (`claude-fable-5-2` today), effort high.
- **Opus** (`claude-opus-5-5` today), effort high.
- **The top Codex model** (`gpt-6.3-astra` today), reasoningEffort high.

Fable and Opus count as separate opinions: same provider, different models.

Outside T3 there is no catalog to read: use the ids above, and if a CLI rejects
one, say so and run the rest rather than guess a replacement.

Leave out the model you are running on, since your own view is already in the
thread, and give its seat to the next Codex model (`gpt-6.2-sol` today). That
keeps three opinions with both Claude and Codex on the panel, whoever asks. Any
provider enabled in T3 later (Neon, Gemini) joins the default panel with its
flagship model.

The user can name the panel ("ask Fable and Sol", "just Opus"). "Quick second
opinion" means one model from another lineage. Ask before running more than four.

## 2. Write one neutral brief

Every panelist gets the same self-contained brief, because it starts with none of
this thread's history. Write it once:

- **The question**, as one sentence they can answer.
- **Context**: the goal, the constraints (hard and soft), what has been ruled out
  and why, and the files, docs or brain entries worth reading, by absolute path
  or id. Point at sources instead of retyping them.
- **The options**, if there are any, each described as fairly as its best advocate
  would. Don't rank them and don't say which one you lean toward: a panelist given
  your conclusion tends to hand it back confirmed.
- **What to return**, in this shape:
  - Recommendation (one option, a new one, or "not enough information: need X").
  - Confidence: low, medium or high.
  - The strongest reason for it.
  - The strongest argument against it.
  - What evidence would change their mind.
  - Facts they relied on that could be wrong, each with where they got it.
- **The rules**: read-only. Read files, run read-only commands and search the web
  as needed. Don't edit, commit, push, file tasks, post anywhere, or change brain.
  Say "I don't know" instead of guessing.

Keep secrets and personal data out of the brief, and keep Yair's private details
out unless the question needs them.

## 3. Run them in parallel

In T3: one `delegate_task` per panelist, `mode: "async"`, `role: "research"`
(or `"design"`), `isolation: "shared"`, a `target` with the provider, model and
effort from step 1, and a `title` like `second opinion: <topic> (<model>)`. Start
them in one turn. Don't poll; each result wakes the thread. T3 has no read-only
mode for a child, so the brief's rules are what keep it read-only: check
`git status` in the shared checkout when they finish.

Outside T3, each in the background: `codex-run -m MODEL -f BRIEF` for Codex
(its sandbox is read-only by default), and `claude -p --model MODEL --effort high
--permission-mode plan < BRIEF` for Claude models (plan mode can't edit).

If a panelist fails or times out, say so in the report. Don't rerun it silently
and never fill in an answer for it.

## 4. Check before you weigh

As results arrive, verify every factual claim that their recommendation rests on
(a file says X, a flag exists, a version supports Y) against the source. Mark each
as checked, wrong, or not checkable. One wrong load-bearing fact matters more than
the vote count.

**Round 2, only when it pays.** If the panel split on something that decides the
outcome, send each dissenter the other side's strongest argument, anonymized
("another reviewer argues…"), and ask whether it changes their view. One extra
round at most. Skip it when they agree or split on details.

## 5. Report

Lead with the answer, then the table:

```markdown
**Second opinion: <question>**

Panel: Fable, Opus, GPT-6.3 Astra (all high effort). Rounds: 1.

| Panelist | Recommends | Confidence | Key reason | Strongest objection |
| --- | --- | --- | --- | --- |
| Fable | B | high | … | … |
| Opus | B | medium | … | … |
| Astra | A | medium | … | … |

Agreed: …
Split on: … (and what would settle it)
Facts checked: 4 confirmed, 1 wrong (Astra's claim that X; the file says Y).
My recommendation: B, because … Changed from my own first take: yes/no.
```

Then:

- If the decision is Yair's, end with the question for him. A majority isn't a decision.
- If the decision is yours, act on it, and say so.
- Store anything lasting in brain: the decision with the panel's view as a
  `decision`, or a surprising fact as a `fact`. If the question came up in an Engine
  task, add a task comment with the table.

## Cost

Each panelist is a full agent run on a strong model at high effort. The default
three is the budget. More panelists, higher effort or a second round need a reason
you can state in one line.
