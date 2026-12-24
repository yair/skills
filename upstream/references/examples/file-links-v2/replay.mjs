import { DatabaseSync } from 'node:sqlite';
import { appendFileSync, readFileSync, writeFileSync } from 'node:fs';
import { basename, dirname, isAbsolute, normalize, posix } from 'node:path';
import {
  agentRoots, buildEvidence, extract, isProtected, kind, markdown, path, proposals,
  resolveForm, runtime, sameFile, searchErrors, searchMetrics,
} from './resolution.mjs';

const variants = process.argv.slice(2).length ? process.argv.slice(2) : ['v1', 'v2'];
const overrides = JSON.parse(readFileSync(new URL('./audited-intent.json', import.meta.url), 'utf8'));
const completedTools = new Set(['command_execution', 'file_change', 'dynamic_tool', 'file_search', 'checkpoint']);

function group(rows, key) {
  const table = new Map();
  for (const row of rows) {
    const value = key(row);
    if (!table.has(value)) table.set(value, []);
    table.get(value).push(row);
  }
  return table;
}
function oldTool(payload) {
  const data = payload.data ?? {};
  const input = data.input ?? {};
  switch (payload.itemType) {
    case 'command_execution':
      return typeof (input.command ?? data.command) === 'string' ? {
        type: 'command_execution', input: input.command ?? data.command,
        output: data.rawOutput ?? data.result,
      } : null;
    case 'file_change':
      return typeof input.file_path === 'string' ? { type: 'file_change', fileName: input.file_path } : null;
    case 'image_view':
      return { type: 'dynamic_tool', toolName: 'image_view', input, viewedImagePath: data.imagePath ?? input.file_path };
    case 'dynamic_tool_call':
    case 'mcp_tool_call':
      return { type: 'dynamic_tool', toolName: data.toolName, input, output: data.result };
    default:
      return null;
  }
}

function readDatabase(version) {
  const db = new DatabaseSync('state' + version + '-copy.sqlite', { readOnly: true });
  try {
    const projects = db.prepare('select project_id, workspace_root, deleted_at from projection_projects order by created_at,project_id').all();
    const roots = new Map(projects.map(p => [p.project_id, p.workspace_root]));
    const threads = version === 'v2' ? db.prepare(`
      select thread_id, project_id, deleted_at, default_provider as provider,
        json_extract(payload_json,'$.worktreePath') as worktree_path,
        json_extract(payload_json,'$.historyOrigin') as origin,
        json_extract(payload_json,'$.forkedFrom.runId') as fork_run,
        json_extract(payload_json,'$.forkedFrom.threadId') as parent_thread,
        coalesce(json_extract(payload_json,'$.lineage.sideChat'),0) as side_chat
      from orchestration_v2_projection_threads order by thread_id
    `).all() : db.prepare(`
      select thread_id, project_id, deleted_at, worktree_path,
        json_extract(model_selection_json,'$.provider') as provider
      from projection_threads order by thread_id
    `).all();
    for (const thread of threads) thread.cwd = thread.worktree_path ?? roots.get(thread.project_id) ?? null;
    const byId = new Map(threads.map(t => [t.thread_id, t]));
    let rows;
    let runBounds = new Map();
    if (version === 'v2') {
      const q = `
        select t.thread_id, t.turn_item_id id, t.node_id node, t.run_id run, t.ordinal ord,
          t.updated_at at, t.type, t.payload_json payload,
          case when t.type='assistant_message' then
            coalesce(json_extract(m.payload_json,'$.text'),json_extract(t.payload_json,'$.text'))
          end text
        from orchestration_v2_projection_turn_items t
        left join orchestration_v2_projection_messages m
          on t.type='assistant_message' and m.message_id=json_extract(t.payload_json,'$.messageId')
        order by t.thread_id,t.ordinal,t.turn_item_id
      `;
      rows = [...db.prepare(q).iterate()].flatMap(row => {
        if (row.type === 'assistant_message') return [{ ...row, payload: undefined }];
        if (!completedTools.has(row.type)) return [];
        return [{ ...row, item: JSON.parse(row.payload), payload: undefined }];
      });
      const runs = db.prepare('select run_id,ordinal,status from orchestration_v2_projection_runs').all();
      runBounds = new Map(runs.map(run => [run.run_id, run]));
      rows = rows.filter(row => runBounds.get(row.run)?.status !== 'rolled_back');
    } else {
      const orderedMessages = db.prepare(`
        select m.thread_id,m.message_id id,m.turn_id run,m.created_at at,m.text
        from projection_thread_messages m where m.role='assistant'
      `).all();
      const activities = db.prepare(`
        select thread_id,activity_id id,turn_id run,created_at at,payload_json payload from
        projection_thread_activities where kind='tool.completed'
      `).all();
      rows = [
        ...orderedMessages.map(row => ({ ...row, type: 'assistant_message' })),
        ...activities.flatMap(row => {
          const item = oldTool(JSON.parse(row.payload));
          return item ? [{ ...row, item, type: item.type, payload: undefined }] : [];
        }),
      ].sort((a, b) => a.at.localeCompare(b.at) || Number(a.type !== 'assistant_message') - Number(b.type !== 'assistant_message') || a.id.localeCompare(b.id));
    }
    const byThread = group(rows, row => row.thread_id);
    function inherited(thread, seen = new Set()) {
      if (!thread.fork_run || thread.side_chat) return [];
      const fork = runBounds.get(thread.fork_run);
      const parent = byId.get(thread.parent_thread);
      if (!fork || !parent || seen.has(parent.thread_id)) return [];
      seen.add(parent.thread_id);
      const priorRows = (byThread.get(parent.thread_id) ?? []).filter(row =>
        row.run == null ? parent.origin === 'v1_import' : (runBounds.get(row.run)?.ordinal ?? Infinity) <= fork.ordinal);
      return [...inherited(parent, seen), ...priorRows];
    }
    return { threads, projects: projects.filter(p => !p.deleted_at), byThread, inherited };
  } finally { db.close(); }
}

const isFile = value => value === 'file' || value === 'directory';
const isLivePath = p => isAbsolute(p) && !isProtected(p);
const suffixFor = ref => ref.replaceAll('\\', '/').replace(/^(?:\.\/)+/, '').replace(/\/+$/, '');
const matchesSuffix = (path, suffix) => path === suffix || path.endsWith('/' + suffix);
const toolFileFields = new Set(['path', 'file_path', 'filePath', 'fileName', 'filename', 'absolutePath', 'uri']);
function toolPaths(value, found, depth = 0) {
  if (!value || typeof value !== 'object' || depth > 5) return;
  for (const [key, child] of Object.entries(value)) {
    if (typeof child === 'string' && toolFileFields.has(key) && isAbsolute(child)) found.add(child);
    else if (typeof child === 'object') toolPaths(child, found, depth + 1);
  }
}
const seenEvidence = new WeakMap();
function itemEvidence(item, cwd) {
  let byRoot = seenEvidence.get(item);
  if (!byRoot) seenEvidence.set(item, byRoot = new Map());
  if (byRoot.has(cwd)) return byRoot.get(cwd);
  const found = new Map();
  function add(file, reason) {
    if (typeof file !== 'string' || !isAbsolute(file)) return;
    const normalized = normalize(file.replace(/\/$/, ''));
    if (!found.has(normalized)) found.set(normalized, reason);
  }
  const inputPaths = new Set();
  if (item.type === 'dynamic_tool') toolPaths(item.input, inputPaths);
  if (item.type === 'file_change' || item.type === 'file_search' || item.type === 'checkpoint') toolPaths(item, inputPaths);
  for (const p of inputPaths) add(p, item.type === 'dynamic_tool' ? 'full-path tool input' : 'full-path ' + item.type.replace('_', ' '));
  add(item.viewedImagePath, 'full-path image tool');
  if (item.type === 'command_execution' && typeof item.input === 'string') {
    for (const { path } of markdown.absoluteFilePathMatches(item.input)) add(path, 'full path in command');
    // Also retain quoted absolute operands and output path lines. Never run the saved commands.
    for (const match of item.input.matchAll(/(["'])(\/[^"'\r\n]+)\1/g)) {
      add(match[2], 'full path in command');
    }
    let out = typeof item.output === 'string' ? item.output : '';
    if (out.length > 250_000) out = out.slice(0, 250_000);
    for (const line of out.split('\n')) {
      const match = /^\s*(\/[^\r\n]+?)\s*$/.exec(line);
      if (match) add(match[1], 'full path in command output');
    }
  }
  const derived = buildEvidence([item], cwd);
  let cause = item.type.replaceAll('_', ' ');
  if (item.type === 'command_execution') {
    const command = item.input ?? '';
    cause = /\bcd\s+["']?~/.test(command) ? 'home-relative cd command' :
      /\bcd\s+["']?[^/\s"'$]/.test(command) ? 'relative cd command' :
      /\bcd\s+["']?\//.test(command) ? 'absolute cd command' : 'command operand';
  }
  for (const file of new Set([...derived.stackPaths, ...derived.oursPaths])) add(file, cause);
  byRoot.set(cwd, found);
  return found;
}

function evidenceForReference(reference, metadata, literal, evidence, directories) {
  const suffix = suffixFor(reference);
  const explicit = /^\.{2}\//.test(suffix) || /^~\//.test(suffix);
  if (explicit) {
    if ([...metadata.keys()].some(file => sameFile(file, literal)) && isFile(kind(literal))) {
      return { target: literal, source: 'explicit path confirmed by evidence', candidates: [literal] };
    }
    return { target: null, source: 'explicit path without corroboration', candidates: [] };
  }
  const matches = [...metadata].filter(([file]) => matchesSuffix(file, suffix));
  const existing = [];
  for (const [file, source] of matches) {
    if (isFile(kind(file)) && !existing.some(entry => sameFile(entry[0], file))) existing.push([file, source]);
  }
  const unavailable = matches.filter(([file]) => !isFile(kind(file))).map(([file]) => file);
  if (existing.length === 1) {
    // A second formerly named target can no longer be ruled out merely because its checkout vanished.
    const [target, source] = existing[0];
    if (unavailable.some(file => kind(file) === 'unverified')) {
      return { target: null, source: 'unverified competing path', candidates: [...existing.map(x => x[0]), ...unavailable] };
    }
    return { target, source, candidates: [target], unavailable };
  }
  if (existing.length > 1) return { target: null, source: 'multiple existing paths in tool evidence', candidates: existing.map(e => e[0]), unavailable };
  // Keep weaker folder-derived suggestions visible, but do not use them to label intent.
  const inferred = [...new Set([evidence.stack.path, evidence.ours.path, ...directories.map(root => path.resolveWorkspaceFilePath(suffix, root))]
    .filter(file => isFile(kind(file))))];
  return {
    target: null,
    source: unavailable.length ? 'evidence names an unavailable file' : inferred.length ? 'folder evidence only' : 'no exact path in evidence',
    candidates: unavailable,
    inferred,
  };
}

function classify(web, intended, proposed) {
  if (!intended) return 'unknown';
  if (isFile(web.kind) && sameFile(web.target, intended)) return 'handled';
  if (isFile(web.kind)) return 'wrong-existing';
  if (web.kind === 'unverified') return 'unknown';
  if (sameFile(proposed.stack.gated, intended) || sameFile(proposed.ours.gated, intended)) return 'dead-end-evidence-fixes';
  return 'dead-end-neither-fixes';
}
function status(row) {
  return row.forms.map(form => form.category + '/' + form.mobileStatus).join(',');
}

async function run(version) {
  const { threads, projects, byThread, inherited } = readDatabase(version);
  const firstRefFile = version + '-refs.jsonl';
  const repeatsFile = version + '-later-outcomes.jsonl';
  writeFileSync(firstRefFile, '');
  writeFileSync(repeatsFile, '');
  const dataset = { threads: threads.length, deleted: 0, assistantMessages: 0, refs: 0, refMessages: 0, forked: 0 };
  for (const thread of threads) {
    const rows = byThread.get(thread.thread_id) ?? [];
    if (thread.deleted_at) dataset.deleted++;
    if (thread.fork_run && !thread.side_chat) dataset.forked++;
    const prior = [];
    const wrapped = [];
    const evidenceNames = new Map();
    const first = new Map();
    const newRows = [];
    const repeatRows = [];
    const otherRoots = projects.filter(p => p.project_id !== thread.project_id && p.workspace_root !== thread.cwd).map(p => p.workspace_root);
    const addTool = row => {
      wrapped.push({ sourceThreadId: row.thread_id, sourceItemId: row.id, item: row.item ?? { type: row.type } });
      if (!row.item) return;
      prior.push(row.item);
      for (const [file, reason] of itemEvidence(row.item, thread.cwd)) {
        const existing = evidenceNames.get(file);
        if (!existing || reason.startsWith('full path') || reason.startsWith('full-path')) evidenceNames.set(file, reason);
      }
    };
    for (const row of inherited(thread)) addTool(row);
    let evidence = null;
    for (const row of rows) {
      if (row.type !== 'assistant_message') {
        addTool(row);
        evidence = null;
        continue;
      }
      dataset.assistantMessages++;
      const references = extract(row.text ?? '', thread.cwd ?? undefined);
      const wrappedReply = { sourceThreadId: row.thread_id, sourceItemId: row.id, item: { type: row.type } };
      if (!references.length) { wrapped.push(wrappedReply); continue; }
      evidence ??= buildEvidence(prior, thread.cwd);
      const directories = agentRoots(wrapped, wrappedReply).filter(root => root !== thread.cwd);
      wrapped.push(wrappedReply);
      dataset.refMessages += references.length;
      const rowsToEvaluate = references.map(async ({ key, href, parsed, forms }) => {
        const literal = forms.find(form => form.meta)?.meta?.filePath ?? null;
        const proposed = proposals(parsed.path, literal, thread.cwd, evidence);
        const automatic = evidenceForReference(parsed.path, evidenceNames, literal, proposed, directories);
        const override = overrides.find(entry => entry.database === version &&
          thread.thread_id.startsWith(entry.thread) && href === entry.reference &&
          (entry.firstOnly ? !first.has(key) : entry.ordinalOrMessage === (row.ord ?? row.id)));
        const intended = override && (!override.target || isFile(kind(override.target)))
          ? { target: override.target, source: override.source, candidates: override.target ? [override.target] : [], automatic }
          : automatic;
        const evaluated = await Promise.all(forms.map(form => resolveForm(form, { cwd: thread.cwd, projects: otherRoots, directories })));
        for (const value of evaluated) {
          value.category = classify(value.web, intended.target, proposed);
          value.mobileStatus = classify(value.mobile, intended.target, proposed);
          value.preClickWrong = value.category === 'handled' && !sameFile(literal, intended.target);
          value.mobileOnlyFailure = value.category === 'handled' && !['handled','unknown'].includes(value.mobileStatus);
        }
        return {
          thread: thread.thread_id, message: row.id, run: row.run, ordinal: row.ord ?? null,
          at: row.at, provider: thread.provider, origin: thread.origin ?? (version === 'v1' ? 'v1' : 'native'), cwd: thread.cwd, deleted: Boolean(thread.deleted_at),
          key, reference: href, parsed, rootJoin: literal, literal, literalKind: kind(literal), intended, proposed,
          directories, forms: evaluated,
        };
      });
      // The async callbacks read this reply's evidence before the loop advances.
      for (const evaluated of await Promise.all(rowsToEvaluate)) {
        const earlier = first.get(evaluated.key);
        if (earlier === undefined) {
          first.set(evaluated.key, evaluated);
          dataset.refs++;
          newRows.push(evaluated);
        } else if (status(earlier) !== status(evaluated) || earlier.intended.target !== evaluated.intended.target) {
          repeatRows.push(evaluated);
        }
      }
    }
    appendFileSync(firstRefFile, newRows.map(row => JSON.stringify(row) + '\n').join(''));
    appendFileSync(repeatsFile, repeatRows.map(row => JSON.stringify(row) + '\n').join(''));
  }
  writeFileSync(version + '-dataset.json', JSON.stringify(dataset, null, 2) + '\n');
  console.log(version, dataset, searchMetrics);
}

try {
  for (const version of variants) await run(version);
} finally {
  writeFileSync('search-diagnostics.json', JSON.stringify({ ...searchMetrics, rootsWithErrors: Object.fromEntries(searchErrors) }, null, 2) + '\n');
  await runtime.dispose();
}
