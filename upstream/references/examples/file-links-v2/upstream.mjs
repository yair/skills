import { createRequire, registerHooks } from 'node:module';
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { resolve, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { homedir } from 'node:os';

export const here = fileURLToPath(new URL('.', import.meta.url));
export const main = process.env.T3_MAIN ?? join(homedir(), 'w/.worktrees/t3code-main-replay');
export const stack = process.env.T3_STACK ?? join(homedir(), 'w/.worktrees/t3code-stack-21928');
export const ours = process.env.T3_OURS ?? join(homedir(), 'w/t3code');
const packages = new Map();
for (const parent of ['apps', 'packages']) {
  for (const child of readdirSync(join(main, parent))) {
    const folder = join(main, parent, child);
    if (!existsSync(join(folder, 'package.json'))) continue;
    const pkg = JSON.parse(readFileSync(join(folder, 'package.json'), 'utf8'));
    packages.set(pkg.name, { folder, pkg });
  }
}
const dependencyParents = [
  join(here, 'deps'),
  ...['apps/server', 'packages/shared', 'packages/client-runtime', 'apps/web', 'apps/mobile', 'packages/contracts', ''].map(dir => join(stack, dir)),
].map(dir => pathToFileURL(join(dir, 'package.json')).href);
const fffEntry = createRequire(join(here, 'deps/package.json')).resolve('@ff-labs/fff-node');
registerHooks({
  load(url, context, next) {
    if (url.endsWith('.json') && url.includes(main) && context.format === 'json') {
      return next(url, { ...context, importAttributes: { type: 'json' } });
    }
    return next(url, context);
  },
  resolve(specifier, context, next) {
    if (specifier === '@ff-labs/fff-node' && (context.conditions.has?.('require') ?? context.conditions.includes?.('require'))) {
      return next(fffEntry, context);
    }
    const parent = context.parentURL ?? '';
    if (parent.endsWith('/apps/web/src/markdown-links.ts') && specifier === './terminal-links') {
      return next('data:text/javascript,export function isTerminalLinkActivation() { throw Error("Modifier clicks are outside the replay"); }', context);
    }
    const module = /^(@t3tools\/[^/]+)(\/.*)?$/.exec(specifier);
    if (module && (parent.startsWith(pathToFileURL(main).href) || parent.startsWith(pathToFileURL(here).href))) {
      const source = packages.get(module[1]);
      const key = module[2] ? '.' + module[2] : '.';
      const entry = source?.pkg.exports?.[key];
      if (entry) return next(pathToFileURL(resolve(source.folder, typeof entry === 'string' ? entry : entry.import ?? entry.default ?? entry.types)).href, context);
    }
    try {
      return next(specifier, context);
    } catch (firstError) {
      if (specifier.startsWith('.') && !/\.[^/]+$/.test(specifier) && parent.includes(main) &&
          existsSync(fileURLToPath(new URL(specifier + '.ts', parent)))) {
        return next(specifier + '.ts', context);
      }
      if (/^[\w@]/.test(specifier) && !specifier.startsWith('node:')) {
        for (const parentURL of dependencyParents) {
          try { return next(specifier, { ...context, parentURL }); } catch {}
        }
      }
      throw firstError;
    }
  },
});
export const load = (dir) => import(pathToFileURL(join(main, dir)).href);
