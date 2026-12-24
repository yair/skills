# File-link replay against upstream main (V2 schema)

The harness behind the 2026-11-21 decision to drop the thread-evidence
file-link matcher (issue #10553, PRs #20861, #21927 and #21928; brain
ef417400). It replays every relative file reference in assistant replies
through main's real code, and compares the result with the two evidence
matchers. Use it as the starting point for the next "does main still get
this wrong?" question, rather than writing a replay from nothing.

It was written by Codex against main `47525fa3d6`, the stack at `cb6667b573`
and #20861 at `c707e66cce`. It has not been rerun since those checkouts were
removed, so expect to adapt import paths and table names.

## Files

| File | What it does |
|---|---|
| `upstream.mjs` | Paths of the three checkouts (`main`, `stack`, `ours`), plus a module loader hook. The hook resolves `@t3tools/*` to the main checkout's sources and resolves npm packages from `deps/` and the checkouts' `node_modules`. |
| `server.mjs` | Runs main's real `WorkspaceEntries.search` (Effect layer, native `fff-node` index) for a root and query. |
| `resolution.mjs` | Main's chip extraction (production remark/rehype pipeline), the pre-click href and tooltip, transcriptions of the web click and mobile tap branches, and both matchers' proposals. |
| `replay.mjs` | Reads `statev1-copy.sqlite` and `statev2-copy.sqlite` from the current directory and writes `v1-refs.jsonl`, `v2-refs.jsonl`, the later-outcome files and `search-diagnostics.json`. |
| `fixtures.mjs` | 141 synthetic scenarios with made-up paths (`@app`, `@other`, `@tmp`…), built under `fixtures/`. Results go to `synthetic-results.json`. The two `~/…` scenarios are marked `hostDependent`, because the resolver infers a home from the workspace path (and leaves `~` literal when it can't), never the scenario directory, so leave them out of tallies. The list is publishable. |
| `audited-intent.json` | Manual overrides of the "intended file" for specific thread and reference pairs. It ships empty: the real one named private paths. |
| `deps/` | `package.json` and lock file for the packages the loader can't find in a checkout. |

## Running it

1. **Copy this whole directory to a scratch directory first**, e.g.
   `cp -r <this dir> "$SCRATCH/replay" && cd "$SCRATCH/replay"`, and do
   everything below there. `npm ci` creates `deps/node_modules`, and
   `fixtures.mjs` creates `fixtures/` beside itself whatever the working
   directory. Inside the skills clone, either would dirty it and stop
   `chezmoi-autoupdate` from fast-forwarding it.
2. **Check out three trees as worktrees**, never in `~/w/t3code`'s own
   checkout. Set `T3_MAIN`, `T3_STACK` and `T3_OURS` to them (the defaults
   are the 2026-11 worktree paths in `upstream.mjs`).
   - `T3_MAIN` is the upstream commit under test.
   - `T3_STACK` and `T3_OURS` each provide one evidence matcher in
     `packages/shared/src/threadFilePaths.ts`, with different APIs:
     - `T3_STACK` exports `collectThreadFilePaths(items, cwd)`,
       `createThreadFilePathIndex(paths)` and
       `matchThreadFilePath(ref, cwd, index)`. That is Julius's stack:
       `git fetch origin pull/21928/head`.
     - `T3_OURS` exports `threadFilePaths(items, cwd)`,
       `buildThreadFilePathIndex(paths)` and
       `matchThreadFilePath(ref, rootJoined, cwd, index)`. That is #20861:
       the fork's `fix/file-chips-thread-paths`.
     - Both checkouts are required. `resolution.mjs` imports both, and
       `replay.mjs` also feeds the paths both collectors find into its
       inference of the intended file. Stubbing them out changes the
       tallies, so there is no main-only mode.
3. **Install dependencies.** Run `pnpm install` in the `T3_STACK` checkout:
   the loader borrows its `node_modules`, which saves installing main's
   whole toolchain twice. Then run `npm ci` in `deps/`.
4. **Apply main's two patches** inside each installed package. Each patch's
   paths are relative to its own package root:

       (cd deps/node_modules/@ff-labs/fff-node && patch -p1 < "$T3_MAIN"/patches/@ff-labs__fff-node@0.11.0.patch)
       (cd deps/node_modules/@effect/platform-node-shared && patch -p1 < "$T3_MAIN"/patches/@effect__platform-node-shared@4.1.5.patch)

   Match the versions to what `deps/package-lock.json` and main's
   `patches/` then hold. Without the patches, search and process spawning
   differ from the shipped server.
5. **Take the database copies** into the scratch directory with SQLite's
   backup, under the names `replay.mjs` opens:

       sqlite3 -readonly ~/.t3/userdata/statev2.sqlite ".backup statev2-copy.sqlite"
       sqlite3 -readonly ~/.t3/userdata/state.sqlite ".backup statev1-copy.sqlite"   # only for V1

6. **Run** from the scratch directory. `replay.mjs` takes the variants to
   replay (`v1`, `v2`; both by default, and it stops on a missing copy):

       GIT_OPTIONAL_LOCKS=0 node --experimental-strip-types replay.mjs v2
       GIT_OPTIONAL_LOCKS=0 node --experimental-strip-types fixtures.mjs

7. **Tally and clean up.** Write the tallies from the JSONL files by hand or
   with a throwaway script. Then delete the scratch directory: it holds
   private thread text and paths.

## Schema notes (statev2.sqlite, November 2026)

- Messages and tool items are in `orchestration_v2_projection_turn_items`,
  ordered by `ordinal`. Join `orchestration_v2_projection_messages` for the
  rendered assistant text.
- Threads are in `orchestration_v2_projection_threads`, runs in
  `orchestration_v2_projection_runs`, and projects in `projection_projects`
  (`workspace_root`).
- Threads migrated from V1 show up twice, in V1 and in V2 as `v1_import`.
  Count the two databases separately, never summed.
- Only run forks inherit items; node forks don't.

## Lessons from the run

- "Intent unknown" dominates. 467 of 539 V2 references had no evidence
  naming the file. Report it as its own class, and don't count an existing
  root join as proof of intent.
- Disk state today is not disk state then. The one "win" was a snapshot
  committed after the reply. Check the dates of a target before calling it
  a regression.
- Model mobile separately. Its media branch skips the lookup that web runs.
