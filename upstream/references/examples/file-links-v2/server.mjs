import { load } from './upstream.mjs';
const Effect = await import('effect/Effect');
const Layer = await import('effect/Layer');
const ManagedRuntime = await import('effect/ManagedRuntime');
const NodeServices = await import('@effect/platform-node/NodeServices');
const WorkspaceEntries = await load('apps/server/src/workspace/WorkspaceEntries.ts');
const WorkspacePaths = await load('apps/server/src/workspace/WorkspacePaths.ts');
const layer = WorkspaceEntries.layer.pipe(
  Layer.provide(WorkspacePaths.layer),
  Layer.provide(NodeServices.layer),
);
export const runtime = ManagedRuntime.make(layer);
export const serverSearch = (cwd, query, limit) => runtime.runPromise(Effect.gen(function* () {
  const workspaceEntries = yield* WorkspaceEntries.WorkspaceEntries;
  return yield* workspaceEntries.search({ cwd, query, limit, kind: 'file' });
}));
