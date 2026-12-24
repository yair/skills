import { load, stack, ours } from './upstream.mjs';
import { serverSearch, runtime } from './server.mjs';
import { statSync, realpathSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, isAbsolute, resolve, sep } from 'node:path';

const { unified } = await import('unified');
const { default: remarkParse } = await import('remark-parse');
const { default: remarkRehype } = await import('remark-rehype');
const { defaultUrlTransform } = await import('react-markdown');
const pipeline = await load('packages/shared/src/markdownPipeline.ts');
const { renderCodexInlineDirectivesAsMarkdown } = await load('packages/shared/src/codexMarkdownDirectives.ts');
const markdown = await load('packages/shared/src/markdownLinks.ts');
const web = await load('apps/web/src/markdown-links.ts');
const mobileMarkdown = await load('apps/mobile/src/lib/markdownLinks.ts');
const mobileDocument = await load('apps/mobile/src/lib/markdownDocument.ts');
const { ENRICHED_INLINE_FILE_LINK_REGEX } = await load('apps/mobile/src/lib/enrichedLinkPresentation.ts');
const mobileFile = await load('apps/mobile/src/features/files/filePath.ts');
const mobileMedia = await load('apps/mobile/src/lib/markdownMedia.ts');
const basenames = await load('packages/client-runtime/src/workspaceBasenameLookup.ts');
const path = await load('packages/shared/src/path.ts');
const fileLinks = await load('packages/shared/src/fileLinks.ts');
const { mediaMimeTypeFromExtension } = await load('packages/shared/src/mediaPreview.ts');
const stackMatcher = await import(stack + '/packages/shared/src/threadFilePaths.ts');
const oursMatcher = await import(ours + '/packages/shared/src/threadFilePaths.ts');
export { runtime, markdown, path, fileLinks };

const plain = unified().use(remarkParse).use(pipeline.CHAT_MARKDOWN_REMARK_PLUGINS)
  .use(remarkRehype, { allowDangerousHtml: true }).use(pipeline.CHAT_MARKDOWN_REHYPE_PLUGINS);
const breaks = unified().use(remarkParse).use(pipeline.CHAT_MARKDOWN_REMARK_PLUGINS_WITH_BREAKS)
  .use(remarkRehype, { allowDangerousHtml: true }).use(pipeline.CHAT_MARKDOWN_REHYPE_PLUGINS);

function normalizeHref(href) {
  const normal = markdown.normalizeMarkdownLinkDestination(href);
  const rewritten = web.rewriteMarkdownFileUriHref(normal) ?? normal;
  return /^[A-Za-z]:[\\/]/.test(rewritten) ? rewritten.replaceAll('\\', '/') : rewritten;
}

export function extract(text, cwd) {
  const linkCandidates = new Set(markdown.extractMarkdownLinkHrefs(renderCodexInlineDirectivesAsMarkdown(text))
    .map(pipeline.decodeMarkdownLinkEscapes).map(normalizeHref));
  const spanCandidates = new Set(markdown.extractInlineCodeSpans(text));
  const references = new Map();
  if (!/[<`\[]/.test(text)) return [];
  function visit(node) {
    let type, raw;
    if (node.tagName === 'a' && typeof node.properties.href === 'string') {
      type = 'link';
      raw = normalizeHref(defaultUrlTransform(node.properties.href));
    } else if (node.tagName === 'code' && node.properties.dataInlineCode != null) {
      type = 'inline';
      raw = (node.children ?? []).map(child => child.value ?? '').join('');
    }
    if (type) {
      const href = type === 'inline' ? markdown.inlineCodeFilePathCandidate(raw) : raw;
      const parsed = href == null ? null : markdown.parseMarkdownFileLink(href);
      if (parsed && markdown.isRelativeFilePath(parsed.path)) {
        const meta = type === 'inline' ? web.resolveInlineCodeFileLinkMeta(raw, cwd) :
          web.resolveMarkdownFileLinkMeta(href, cwd);
        const key = JSON.stringify([parsed.path, parsed.line, parsed.column, parsed.endLine]);
        const extractor = type === 'inline' ? spanCandidates.has(raw.trim()) : linkCandidates.has(raw);
        const existing = references.get(key);
        if (existing) {
          if (!existing.forms.some(form => form.type === type && form.raw === raw)) {
            existing.forms.push({ type, raw, href, extractor, meta });
          }
        } else references.set(key, { key, href, parsed, forms: [{ type, raw, href, extractor, meta }] });
      }
    }
    for (const child of node.children ?? []) visit(child);
  }
  const parser = pipeline.shouldPreserveAssistantLineBreaks(text) ? breaks : plain;
  visit(parser.runSync(parser.parse(text)));
  return [...references.values()];
}

export const prohibitedRoot = resolve(homedir(), '.t3');
const within = (file, root) => file === root || file.startsWith(root + sep);
export const isProtected = (file) => typeof file === 'string' && isAbsolute(file) && within(resolve(file), prohibitedRoot);
const stats = new Map();
export function kind(file) {
  if (file == null || !isAbsolute(file)) return file == null ? 'missing' : 'unverified';
  if (isProtected(file)) return 'unverified';
  if (!stats.has(file)) {
    try {
      const real = realpathSync(file);
      if (isProtected(real)) stats.set(file, 'unverified');
      else {
        const stat = statSync(real);
        stats.set(file, stat.isFile() ? 'file' : stat.isDirectory() ? 'directory' : 'special');
      }
    } catch (error) {
      stats.set(file, ['ENOENT', 'ENOTDIR'].includes(error.code) ? 'missing' : 'unverified');
    }
  }
  return stats.get(file);
}

export function sameFile(left, right) {
  if (!left || !right) return false;
  if (left === right) return true;
  if (!isAbsolute(left) || !isAbsolute(right) || isProtected(left) || isProtected(right)) return false;
  if (kind(left) === 'missing' || kind(right) === 'missing' || kind(left) === 'unverified' || kind(right) === 'unverified') return false;
  return realpathSync(left) === realpathSync(right);
}

const searchCache = new Map();
export const searchMetrics = { searches: 0, truncated: 0, errors: 0, skipped: 0, coldRetried: 0 };
export const searchErrors = new Map();
const searchRootBlocked = root => !isAbsolute(root) || within(prohibitedRoot, resolve(root)) || isProtected(root);
async function searchEntries(root, query) {
  const key = JSON.stringify([root, query]);
  if (!searchCache.has(key)) {
    searchCache.set(key, (async () => {
      if (query === null) return { root, entries: [] };
      if (searchRootBlocked(root)) {
        searchMetrics.skipped++;
        return { root, entries: [], skipped: true };
      }
      if (kind(root) !== 'directory') return { root, entries: [] };
      searchMetrics.searches++;
      try {
        let result = await serverSearch(root, query, basenames.WORKSPACE_BASENAME_LOOKUP_LIMIT);
        // Search can run against an index while it scans. Give a new root a chance to populate
        // so transient startup misses don't become regression evidence.
        if (result.truncated && result.entries.length < basenames.WORKSPACE_BASENAME_LOOKUP_LIMIT) {
          searchMetrics.coldRetried++;
          for (let attempt = 0; attempt < 3 && result.truncated && result.entries.length < basenames.WORKSPACE_BASENAME_LOOKUP_LIMIT; attempt++) {
            await new Promise(ready => setTimeout(ready, 125));
            result = await serverSearch(root, query, basenames.WORKSPACE_BASENAME_LOOKUP_LIMIT);
          }
        }
        if (result.truncated) searchMetrics.truncated++;
        return { root, entries: result.entries, truncated: result.truncated };
      } catch (error) {
        searchMetrics.errors++;
        searchErrors.set(root, String(error).split('\n')[0]);
        return { root, entries: [], error: true };
      }
    })());
  }
  return searchCache.get(key);
}
function qualify(root, file) {
  if (!file) return null;
  return root ? path.resolveWorkspaceFilePath(file, root) : file;
}
const result = (target, route, searched = []) => ({
  target,
  route,
  kind: kind(target),
  skippedSearch: searched.some(result => result.skipped || result.error),
  truncatedSearch: searched.some(result => result.truncated),
});
export function agentRoots(rows, current) {
  return basenames.agentWorkingDirectories([...rows, current], current);
}

async function webClick(form, { cwd, projects, directories, canRead = true }) {
  const meta = form.meta;
  if (!meta) return result(null, 'no-chip');
  const literal = meta.filePath;
  const media = mediaMimeTypeFromExtension(meta.basename.slice(meta.basename.lastIndexOf('.'))) !== null;
  const panel = meta.workspaceRelativePath ?? (!media && path.isHostPath(literal) ? literal : null);
  const ref = meta.workspaceLookupPath;
  if (!panel) return result(literal, media ? 'media-literal' : 'no-panel');
  if (!ref || !cwd || !canRead || basenames.workspaceLinkLookupQuery(panel, cwd) === null ||
      basenames.workspaceLinkLookupQuery(ref, cwd) === null) return result(literal, 'literal-explicit');
  const basename = basenames.needsWorkspaceBasenameLookup(ref);
  if (!basename && kind(literal) !== 'missing') return result(literal, 'literal-path-guard');
  const searched = [];
  const searchRoot = async root => {
    const found = await searchEntries(root, basenames.workspaceLinkLookupQuery(ref, root));
    searched.push(found);
    return found;
  };
  const own = await searchRoot(cwd);
  const ownMatch = basenames.pickWorkspaceLinkMatch(ref, cwd, own.entries);
  if (ownMatch !== null) return result(qualify(cwd, ownMatch), 'own-search', searched);
  if (projects.length + directories.length === 0 || (basename && kind(literal) !== 'missing')) {
    return result(literal, 'literal', searched);
  }
  const projectMatch = basenames.pickProjectLinkMatch(ref, await Promise.all(projects.map(searchRoot)));
  if (projectMatch) return result(projectMatch, 'other-project-search', searched);
  if (directories.length === 0) return result(literal, 'literal', searched);
  const agentPaths = directories.map(root => qualify(root, ref));
  const agentFile = agentPaths.find(file => kind(file) === 'file');
  if (agentFile) return result(agentFile, 'agent-literal', searched);
  if (basename) {
    const nested = await basenames.findAgentDirectoryMatch(ref, directories, searchRoot);
    if (nested) return result(nested, 'agent-basename-search', searched);
  }
  return result(literal, 'literal', searched);
}

async function mobileTap(form, { cwd, projects, directories, canRead = true }) {
  let href = form.href;
  if (form.type === 'inline') {
    const rewritten = mobileDocument.markdownWithInlineFileLinks('`' + form.raw + '`', ENRICHED_INLINE_FILE_LINK_REGEX);
    const nativeLink = markdown.extractMarkdownLinkHrefs(rewritten)[0];
    if (!nativeLink) return result(null, 'no-mobile-chip');
    href = pipeline.decodeMarkdownLinkEscapes(nativeLink);
  }
  const presentation = mobileMarkdown.resolveMarkdownLinkPresentation(href);
  if (presentation.kind !== 'file') return result(null, 'no-mobile-chip');
  const media = mobileMedia.resolveMarkdownMediaPreview(href, { environmentId: 'fixture', threadId: 'thread', workspaceRoot: cwd });
  if (media && media.kind !== 'file') {
    return result(qualify(cwd, media.source.resource?.path ?? presentation.path), 'mobile-media-' + media.kind);
  }
  const target = mobileFile.resolveFileLinkPath(cwd, presentation.path);
  if (target === null) return result(null, 'mobile-path-rejected');
  const relative = mobileFile.resolveWorkspaceRelativeFilePath(cwd, target);
  const original = qualify(cwd, relative ?? target);
  if (!cwd || !relative || /[\\/]$/.test(presentation.path) ||
      basenames.workspaceLinkLookupQuery(presentation.path, cwd) === null || !canRead) {
    return result(original, 'literal-explicit');
  }
  const searched = [];
  const searchRoot = async root => {
    const found = await searchEntries(root, basenames.workspaceLinkLookupQuery(relative, root) ?? relative);
    searched.push(found);
    return found;
  };
  const own = await searchRoot(cwd);
  let match = basenames.pickWorkspaceLinkMatch(relative, cwd, own.entries);
  const otherProject = match === null;
  if (otherProject && projects.length) match = basenames.pickProjectLinkMatch(relative, await Promise.all(projects.map(searchRoot)));
  const basename = basenames.needsWorkspaceBasenameLookup(relative);
  if (match === null) {
    if (directories.length === 0 || kind(original) !== 'missing') return result(original, 'literal', searched);
    const agentFile = directories.map(root => qualify(root, relative)).find(file => kind(file) === 'file');
    if (agentFile) return result(agentFile, 'agent-literal', searched);
    if (basename) {
      const nested = await basenames.findAgentDirectoryMatch(relative, directories, searchRoot);
      if (nested) return result(nested, 'agent-basename-search', searched);
    }
    return result(original, 'literal', searched);
  }
  if (match === relative) return result(original, 'literal', searched);
  const originalKind = kind(original);
  if (originalKind === 'unverified' || (basename && !otherProject ? originalKind === 'directory' : originalKind !== 'missing')) {
    return result(original, 'literal-path-guard', searched);
  }
  return result(qualify(cwd, match), otherProject ? 'other-project-search' : 'own-search', searched);
}

export function buildEvidence(items, cwd) {
  const stackPaths = stackMatcher.collectThreadFilePaths(items, cwd);
  const oursPaths = oursMatcher.threadFilePaths(items, cwd);
  return {
    stackPaths,
    oursPaths,
    stack: stackMatcher.createThreadFilePathIndex(stackPaths),
    ours: oursMatcher.buildThreadFilePathIndex(oursPaths),
  };
}
export function proposals(ref, literal, cwd, evidence) {
  const stack = stackMatcher.matchThreadFilePath(ref, cwd, evidence.stack);
  const ours = oursMatcher.matchThreadFilePath(ref, literal, cwd, evidence.ours);
  return {
    stack: { path: stack, kind: kind(stack), gated: kind(literal) === 'missing' && kind(stack) === 'file' ? stack : null },
    ours: { path: ours, kind: kind(ours), gated: kind(literal) === 'missing' && kind(ours) === 'file' ? ours : null },
  };
}

export async function resolveForm(form, config) {
  const [web, mobile] = await Promise.all([webClick(form, config), mobileTap(form, config)]);
  return {
    type: form.type,
    href: form.href,
    extractor: form.extractor,
    preClickHref: form.meta?.targetPath ?? null,
    preClickTooltip: form.meta?.targetPath ?? null,
    web: { ...web, line: form.meta?.line ?? null },
    mobile: { ...mobile, line: mobile.route.startsWith('mobile-media') ? null : markdown.parseMarkdownFileLink(form.href ?? '')?.line ?? null },
  };
}

export function fixtureForm(ref, cwd, type = 'link', base = cwd) {
  return {
    type,
    raw: ref,
    href: type === 'inline' ? markdown.inlineCodeFilePathCandidate(ref) : ref,
    meta: type === 'inline' ? web.resolveInlineCodeFileLinkMeta(ref, cwd, base) : web.resolveMarkdownFileLinkMeta(ref, cwd, base),
  };
}
