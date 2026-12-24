import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { here } from './upstream.mjs';
import {
  agentRoots, buildEvidence, extract, fixtureForm, kind, markdown, proposals, resolveForm, runtime, sameFile,
} from './resolution.mjs';

const fixtures = join(here, 'fixtures');
const cmd = input => ({ type: 'command_execution', input });
const edit = fileName => ({ type: 'file_change', fileName });
const read = file_path => ({ type: 'dynamic_tool', input: { file_path } });
const search = (...paths) => ({ type: 'file_search', results: paths.map(fileName => ({ fileName })) });
const cases = [];
const add = (suite, name, ref, want, items = [], options = {}) =>
  cases.push({ suite, name, ref, want, items, ...options });
const original = (name, ref, want, items, options) => add('file-link-cases.ts', name, ref, want, items, options);
const old = (name, ref, want, items, options) => add('#20861', name, ref, want, items, options);
const stack = (name, ref, want, items, options) => add('#21927/#21928', name, ref, want, items, options);
const probe = (name, ref, want, items, options) => add('Adversarial and replay-derived', name, ref, want, items, options);

original('Absolute cd and cat', 'src/a.ts', '@other/src/a.ts', [cmd('cd @other && cat src/a.ts')]);
original('Absolute cd with pipe', 'src/a.ts', '@other/src/a.ts', [cmd('cd @other && cat src/a.ts | head -20')]);
original('Absolute cd with stderr redirect', 'src/a.ts', '@other/src/a.ts', [cmd('cd @other && cat src/a.ts 2>/dev/null')]);
original('Absolute cd with a file operand glob', 'src/a.ts', '@other/src/a.ts', [cmd('cd @other && ls src/*.ts')]);
original('Codex bash -lc wrapper', 'src/a.ts', '@other/src/a.ts', [cmd("/bin/bash -lc 'cd @other && cat src/a.ts'")]);
original('Codex bash -lc with interleaved quotes', 'src/a.ts', '@other/src/a.ts', [cmd(`/bin/bash -lc 'cd @other && grep '"'"'x'"'"' src/a.ts'`)]);
const out = 'out/preview-read/sheet.png';
const sub = '@app/skills/ceramics';
original('Claude Code separate relative cd', out, sub + '/' + out, [cmd('cd skills/ceramics'), cmd('python3 render.py --out ' + out)]);
original('Separate cd with absolute edit', out, sub + '/' + out, [cmd('cd skills/ceramics'), edit(sub + '/' + out)]);
original('Separate cd with absolute edit but root-inferred shadow', out, sub + '/' + out, [cmd('cd skills/ceramics'), cmd('python3 render.py --out ' + out), edit(sub + '/' + out)]);
original('Full-path edit in sibling worktree', 'docs/design/rounds/round-02/brief.md', '@sibling/docs/design/rounds/round-02/brief.md', [edit('@sibling/docs/design/rounds/round-02/brief.md')], { worktrees: ['@sibling'] });
original('Full-path read in another registered project', 'references/guide.md', '@other/packages/pkg/references/guide.md', [read('@other/packages/pkg/references/guide.md')], { projects: ['@other'] });

old('Collector: fileName and changes', 'rules/index.ts', '@other/src/api/rules/index.ts', [{ ...edit('@other/src/api/rules/categories.ts'), changes: [{ path: '@other/src/api/rules/index.ts' }] }]);
old('Collector: full-path read', 'meeting/summary.md', '@other/meeting/summary.md', [read('@other/meeting/summary.md')]);
old('Collector: viewed image path', 'tmp/shot.png', '@tmp/shot.png', [{ type: 'dynamic_tool', viewedImagePath: '@tmp/shot.png' }]);
old('Collector: full-path search result', 'docs/guide.md', '@other/docs/guide.md', [search('@other/docs/guide.md')]);
old('Collector: absolute command operand', 'raw/remote.mp3', '@other/meeting/raw/remote.mp3', [cmd('ffmpeg -i "@other/meeting/raw/remote.mp3" out.wav')]);
old('Collector: absolute /etc-shaped path', 'etc/hosts', '@other/etc/hosts', [cmd("cat '@other/etc/hosts'")]);
old('Relative item and duplicate path', 'src/app.ts', '@app/src/app.ts', [edit('src/app.ts'), edit('@app/src/app.ts'), read('@app/src/app.ts'), cmd('sed -n 1,20p src/app.ts')]);
old('Same-command cd and piped basename', 'manifest.json', '@other/meeting/manifest.json', [cmd('cd @other/meeting; cat README.md; cat manifest.json | head -80; ls raw slides; ls ../meeting-41')]);
old('Governing cwd with another relative cd', 'meeting-42/notes.md', '@other/meeting-42/notes.md', [cmd('cd @other && wc -l meeting-42/notes.md && cd meeting-42/raw && ls')]);
old('Relative cd into a sibling project', 'src/api/rules/categories.ts', '@other/src/api/rules/categories.ts', [cmd('cd ../other && cat src/api/rules/categories.ts')]);
old('Relative cd directory evidence', 'raw/remote.mp3', '@other/raw/remote.mp3', [cmd('cd ../other/raw && ls')]);
old('Ignore non-governing cd before pipe', 'src/app.ts', '@app/src/app.ts', [cmd('cd @other | cat src/app.ts')], { files: ['@other/src/app.ts'] });
old('Ignore non-governing cd before ||', 'src/b.ts', '@app/src/b.ts', [cmd('cd @other || cat src/b.ts')], { files: ['@other/src/b.ts'] });
old('Bare cd and popd reset evidence', 'unknown/home.ts', '@app/unknown/home.ts', [cmd('cd @other; cd; cat unknown/home.ts; popd; cat unknown/stack.ts')]);
old('Ignore unknown cd and glob operands', 'raw/notes.md', '@other/raw/notes.md', [cmd('ls raw && cd - && cat notes.md'), cmd('cd $HOME/notes && cat raw/notes.md'), cmd('cd @tmp; grep -n "x.*y" -- "*.md" $FILE')]);
old('Quoted full path with spaces and redirects', 'raw/recording.mp3', '@other/meeting 42/raw/recording.mp3', [cmd('cat "@other/meeting 42/raw/recording.mp3" > @tmp/out.txt --log=@tmp/x.log')]);
old('Quoted relative filename with spaces', 'docs/my%20guide.md', '@other/docs/my guide.md', [cmd('cd @other && cat "docs/my guide.md"')]);
old('Whole segment match', 'rules/categories.ts', '@app/rules/categories.ts', [edit('@other/myrules/categories.ts')], { files: ['@other/myrules/categories.ts'] });
old('Keep existing root join over worktree', 'docs/guide.md', '@app/docs/guide.md', [edit('@app/docs/guide.md'), edit('@app/.worktrees/other/docs/guide.md')], { files: ['@app/.worktrees/other/docs/guide.md'] });
old('Decline ambiguous slashed suffixes', 'src/index.ts', null, [edit('@app/repo-a/src/index.ts'), edit('@app/repo-b/src/index.ts')], { files: ['@app/repo-a/src/index.ts', '@app/repo-b/src/index.ts'] });
old('Leave bare basename to existing lookup', 'index.ts', '@other/notes/index.ts', [edit('@other/notes/index.ts')], { projects: ['@other'] });
old('Leave explicit ../ to literal resolution', '../other/notes/index.ts', '@other/notes/index.ts', [edit('@other/notes/index.ts')]);
old('Leave home-relative to literal resolution', '~/notes/index.ts', '@home/notes/index.ts', [edit('@home/notes/index.ts')], { homeForm: true });
old('Outside directory evidence with absolute cd', 'raw/remote.mp3', '@other/raw/remote.mp3', [cmd('cd @other; ls raw slides')]);
old('Outside directory evidence after relative cd', 'raw/remote.mp3', '@other/raw/remote.mp3', [cmd('cd ../other/raw && ls')]);
old('Inside directory is not a matcher candidate', 'src/index.ts', '@app/apps/web/src/index.ts', [edit('@app/apps/web/src/main.ts')]);
old('A root directory shadows a folder guess', 'raw/remote.mp3', '@other/raw/remote.mp3', [edit('@app/raw/glossary.txt'), edit('@other/raw/glossary.txt')], { files: ['@app/raw/glossary.txt', '@other/raw/glossary.txt'] });
old('Decline multiple outside folders', 'raw/remote.mp3', null, [edit('@other/raw/a.txt'), edit('@third/raw/b.txt')], { files: ['@other/raw/remote.mp3', '@third/raw/remote.mp3'] });
old('Decline multiple exact names over folder guess', 'raw/remote.mp3', null, [edit('@other/raw/remote.mp3'), edit('@third/raw/remote.mp3'), edit('@tmp/raw/other.txt')], { files: ['@other/raw/remote.mp3', '@third/raw/remote.mp3', '@tmp/raw/remote.mp3'] });
old('Leading dot-slash', './raw/remote.mp3', '@other/raw/remote.mp3', [edit('@other/raw/remote.mp3')]);
old('POSIX is case-sensitive', 'RAW/remote.mp3', null, [edit('@other/raw/remote.mp3')], { files: ['@other/raw/remote.mp3'] });
old('Binding retains :line', 'references/notes.md:12', '@other/references/notes.md', [edit('@other/references/notes.md')]);
old('No match retains the literal join', 'src/app.ts', '@app/src/app.ts', [edit('@other/app.ts')], { files: ['@other/app.ts'] });
old('Without workspace root', 'raw/remote.mp3', '@other/raw/remote.mp3', [edit('@other/raw/remote.mp3')], { rootless: true });
old('Markdown preview uses its own base', 'docs/guide.md', '@app/packages/a/docs/guide.md', [edit('@other/docs/guide.md')], { base: '@app/packages/a', surface: 'Web preview metadata only' });
old('Absolute link control', '@app/a/b.ts', '@app/a/b.ts', [edit('@other/a/b.ts')]);

stack('Collected absolute tool path with position', 'rules/categories.ts:2', '@other/src/api/rules/categories.ts', [read('@other/src/api/rules/categories.ts')]);
stack('Full-path nested ignored Git worktree', 'docs/guide.md', '@app/.worktrees/feature/docs/guide.md', [edit('@app/.worktrees/feature/docs/guide.md')], { worktrees: ['@app/.worktrees/feature'], ignored: '.worktrees/' });
stack('Directory evidence recovers media after absolute cd', 'raw/recording.mp3', '@other/raw/recording.mp3', [cmd('cd @other && ls raw')]);
stack('No root with folder evidence', 'raw/recording.mp3', '@other/raw/recording.mp3', [cmd('cd @other && ls raw')], { rootless: true });
stack('Explicit ./ and :line:column', './docs/guide.md:12:3', '@other/docs/guide.md', [search('@other/docs/guide.md', '@third/docs/notes.md')]);
stack('Bare names are intentionally left to main', 'guide.md', '@other/docs/guide.md', [search('@other/docs/guide.md')]);
stack('Explicit ../ stays relative to workspace', '../other/docs/guide.md', '@other/docs/guide.md', [search('@other/docs/guide.md')]);
stack('Explicit home-relative path bypasses evidence', '~/docs/guide.md', '@home/docs/guide.md', [search('@home/docs/guide.md')], { homeForm: true });
stack('Interior traversal is declined by stack', 'docs/../guide.md', '@app/guide.md', [search('@other/guide.md')], { files: ['@other/guide.md'] });
stack('Whole path segments only', 'docs/guide.md', null, [search('@other/mydocs/guide.md')], { files: ['@other/mydocs/guide.md'] });
stack('Mismatched POSIX case', 'DOCS/guide.md', null, [search('@other/docs/guide.md')], { files: ['@other/docs/guide.md'] });
stack('Exact root match', 'docs/guide.md', '@app/docs/guide.md', [search('@app/docs/guide.md')]);
stack('Root-relative search result blocks outside hit', 'docs/guide.md', '@app/docs/guide.md', [search('./docs/guide.md', '@other/docs/guide.md')], { files: ['@other/docs/guide.md'] });
stack('Inside folder-only evidence', 'docs/guide.md', '@app/packages/web/docs/guide.md', [search('@app/packages/web/docs/notes.md')]);
stack('Root folder blocks outside folder guess', 'docs/guide.md', '@other/docs/guide.md', [search('./docs/notes.md', '@other/docs/notes.md')], { files: ['@app/docs/notes.md', '@other/docs/notes.md'] });
stack('Unique outside folder fallback', 'docs/guide.md', '@other/docs/guide.md', [search('@other/docs/notes.md')]);
stack('Multiple outside folders', 'docs/guide.md', null, [search('@other/docs/notes.md', '@third/docs/notes.md')], { files: ['@other/docs/guide.md', '@third/docs/guide.md'] });
stack('Multiple inside exact search hits', 'docs/guide.md', null, [search('@app/one/docs/guide.md', '@app/two/docs/guide.md', '@other/docs/notes.md')], { files: ['@app/one/docs/guide.md', '@app/two/docs/guide.md'] });
stack('Quoted sibling directory and quoted file', 'docs/my%20guide.md', '@other space/docs/my guide.md', [cmd('cd "../other space" && cat "docs/my guide.md"')]);
stack('Codex wrapper containing relative cd', 'src/wrapped.ts', '@other/src/wrapped.ts', [cmd("/bin/bash -lc 'cd ../other && cat src/wrapped.ts'")]);
stack('ACP-like tool relative input is rooted to the thread', 'docs/local.md', '@app/docs/local.md', [{ type: 'dynamic_tool', toolName: 'Read', input: { path: 'docs/../docs/local.md' } }]);
stack('Verified candidate present, root missing', 'docs/readme.md:12:3', '@other/docs/readme.md', [edit('@other/docs/readme.md')]);
stack('Verified candidate and existing root', 'docs/readme.md:12:3', '@app/docs/readme.md', [edit('@other/docs/readme.md')], { files: ['@other/docs/readme.md'] });
stack('Candidate missing', 'docs/readme.md:12:3', null, [edit('@other/docs/readme.md')]);
stack('Candidate is a directory', 'docs/readme.md:12:3', null, [edit('@other/docs/readme.md')], { dirs: ['@other/docs/readme.md'] });
stack('No filesystem read permission', 'docs/guide.md', '@other/docs/guide.md', [edit('@other/docs/guide.md')], { canRead: false, projects: ['@other'] });
stack('Rootless candidate with literal percent, spaces and hash', 'docs/guide.ts:12:3', '@other/read%20 #?/docs/guide.ts', [edit('@other/read%20 #?/docs/guide.ts')], { rootless: true });

probe('Claude relative workspace cd succeeds when suffix is visible', 'src/a.ts', '@app/pkg/src/a.ts', [cmd('cd pkg && cat src/a.ts')]);
probe('Claude relative cd into ignored output folder', 'src/a.ts', '@app/ignore/src/a.ts', [cmd('cd ignore && cat src/a.ts')], { ignored: 'ignore/' });
probe('Separate absolute cd can rescue a later relative command', 'src/a.ts', '@other/src/a.ts', [cmd('cd @other'), cmd('cat src/a.ts')]);
probe('Home-relative cd', 'raw/a.txt', '@home/records/raw/a.txt', [cmd('cd ~/records && cat raw/a.txt')]);
probe('Glob cd', 'raw/a.txt', '@other/records-2026/raw/a.txt', [cmd('cd @other/records-* && cat raw/a.txt')]);
probe('Bare cd uses home', 'raw/a.txt', '@home/raw/a.txt', [cmd('cd && cat raw/a.txt')]);
probe('cd with an unexpanded variable', 'raw/a.txt', '@other/raw/a.txt', [cmd('cd "$DEST" && cat raw/a.txt')]);
probe('pushd', 'src/a.ts', '@other/src/a.ts', [cmd('pushd @other && cat src/a.ts && popd')]);
probe('Absolute cd inside subshell', 'src/a.ts', '@other/src/a.ts', [cmd('(cd @other && cat src/a.ts)')]);
probe('Subshell cd leaks into later unrelated reference', 'src/a.ts', '@third/src/a.ts', [read('@third/src/a.ts'), cmd('(cd @other && pwd)')], { files: ['@other/src/a.ts'] });
probe('cd left of a pipe leaks into later unrelated reference', 'src/a.ts', '@third/src/a.ts', [read('@third/src/a.ts'), cmd('cd @other | true')], { files: ['@other/src/a.ts'] });
probe('False cd from a bash invocation without -c', 'src/a.ts', '@third/src/a.ts', [edit('@third/src/a.ts'), cmd("bash 'cd @other'")], { files: ['@other/src/a.ts'] });
probe('Here-document hides a later real cd', 'src/a.ts', '@other/src/a.ts', [cmd('cat <<EOF\nhello\nEOF\ncd @other && cat src/a.ts')]);
probe('Double-quoted shell wrapper with escaped quotes', 'src/a.ts', '@other space/src/a.ts', [cmd(String.raw`bash -c "cd \"@other space\" && cat src/a.ts"`)]);
probe('git -C has its own base', 'src/a.ts', '@other/src/a.ts', [cmd('git -C @other diff -- src/a.ts')]);
probe('npm --prefix has its own base', 'src/a.ts', '@other/src/a.ts', [cmd('npm --prefix @other test -- src/a.ts')]);
probe('make -C has its own base', 'src/a.ts', '@other/src/a.ts', [cmd('make -C @other src/a.ts')]);
probe('cargo --manifest-path has its own base', 'src/main.rs', '@other/src/main.rs', [cmd('cargo check --manifest-path @other/Cargo.toml')]);
probe('ACP full absolute read with file_path', 'src/a.ts', '@other/src/a.ts', [read('@other/src/a.ts')]);
probe('ACP camel-case filePath field', 'src/a.ts', '@other/src/a.ts', [{ type: 'dynamic_tool', input: { filePath: '@other/src/a.ts' } }]);
probe('Absolute file creation in /tmp', 'out/screenshot.png', '@tmp/out/screenshot.png', [edit('@tmp/out/screenshot.png')]);
probe('Absolute file edit in home', '.config/tool/profile.json', '@home/.config/tool/profile.json', [edit('@home/.config/tool/profile.json')]);
probe('Subfolder cd but reference is repo-root-relative', 'src/rules/a.ts', '@other/src/rules/a.ts', [cmd('cd @other/src && cat rules/a.ts')]);
probe('Only literal join for slashed agent path', 'src/a.ts', '@other/packages/pkg/src/a.ts', [cmd('cd @other && cat packages/pkg/src/a.ts')]);
probe('Fifth agent directory is outside basename recursion cap', 'a.ts', '@other/packages/pkg/a.ts',
  ['@other','@third','@fourth','@fifth','@sixth'].map(dir => cmd('cd ' + dir)),
  { dirs: ['@third', '@fourth', '@fifth', '@sixth'] });
probe('Fifth agent directory is still checked for literal', 'a.ts', '@other/a.ts',
  ['@other','@third','@fourth','@fifth','@sixth'].map(dir => cmd('cd ' + dir)),
  { dirs: ['@third', '@fourth', '@fifth', '@sixth'] });
probe('Bare filename in ordinary inline code has no web chip', 'a.ts', '@other/a.ts', [edit('@other/a.ts')], { type: 'inline' });
probe('Bare filename with line suffix becomes an inline chip', 'a.ts:7', '@other/src/a.ts', [cmd('cd @other && cat src/a.ts')], { type: 'inline' });
probe('Explicit markdown bare line position can be swallowed as a URL scheme', 'a.ts:7', '@other/src/a.ts', [cmd('cd @other && cat src/a.ts')], { parse: true });
probe('Duplicate basenames in same project pick ranked result', 'a.ts', '@app/z/deep/later/a.ts', [edit('@app/z/deep/later/a.ts')], { files: ['@app/a.ts', '@app/a/a.ts'] });
probe('Duplicate basenames in registered projects cause fallback', 'a.ts', '@other/src/a.ts', [edit('@other/src/a.ts')], { projects: ['@other', '@third'], files: ['@third/src/a.ts'] });
probe('One registered project with duplicate basenames picks ranked result', 'a.ts', '@other/z/deep/later/a.ts', [edit('@other/z/deep/later/a.ts')], { projects: ['@other'], files: ['@other/a.ts'] });
probe('Workspace suffix shadows an original outside the workspace', 'references/guide.md', '@other/references/guide.md', [edit('@other/references/guide.md')], { files: ['@app/snapshots/old/references/guide.md'] });
probe('Existing root shadows exact sibling worktree citation', 'src/a.ts', '@sibling/src/a.ts', [edit('@sibling/src/a.ts')], { worktrees: ['@sibling'], files: ['@app/src/a.ts'] });
probe('Exact ignored nested worktree is suppressed by a regular suffix hit', 'src/a.ts', '@app/.worktrees/feature/src/a.ts', [edit('@app/.worktrees/feature/src/a.ts')], { worktrees: ['@app/.worktrees/feature'], files: ['@app/example/src/a.ts'], ignored: '.worktrees/' });
probe('Ignored nested worktree is skipped for a bare basename', 'a.ts', '@app/.worktrees/feature/src/a.ts', [edit('@app/.worktrees/feature/src/a.ts')], { worktrees: ['@app/.worktrees/feature'], ignored: '.worktrees/' });
probe('Relative link includes ./ and suppresses recovery', './src/a.ts', '@other/src/a.ts', [read('@other/src/a.ts'), cmd('cd @other && cat src/a.ts')]);
probe('Relative qualified link preserves position as it recovers', 'src/a.ts:24:3', '@other/src/a.ts', [cmd('cd @other && cat src/a.ts')]);
probe('Directory links bypass lookup when written with a trailing slash', 'docs/guide/', '@other/docs/guide', [edit('@other/docs/guide')], { targetDirectory: true });
probe('Directory exists at literal workspace location', 'docs/guide/', '@app/docs/guide', [], { targetDirectory: true });
probe('Directory name with file extension stays a directory on mobile', 'a.ts', '@app/a.ts', [edit('@app/src/a.ts')], { targetDirectory: true, files: ['@app/src/a.ts'] });
probe('Mobile audio uses literal before lookup', 'raw/a.mp3', '@other/raw/a.mp3', [cmd('cd @other && cat raw/a.mp3')]);
probe('Mobile PDF uses literal before lookup', 'docs/a.pdf', '@other/docs/a.pdf', [cmd('cd @other && cat docs/a.pdf')]);
probe('Line suffix disables mobile media route', 'docs/a.pdf:4', '@other/docs/a.pdf', [cmd('cd @other && cat docs/a.pdf')]);
probe('SSH shell inside a local environment has a separate namespace', 'src/a.ts', null, [cmd("ssh fixture-host 'cd /remote/project && cat src/a.ts'")], { remote: true });
probe('Paired remote environment searches within its own root', 'src/a.ts', '@app/pkg/src/a.ts', [cmd('cat @app/pkg/src/a.ts')], { remote: true });
probe('Only command output names outside file', 'src/a.ts', '@other/src/a.ts', [{ ...cmd('find .. -name a.ts'), output: '@other/src/a.ts' }]);

probe('Full path in a pipeline, no governing cd', 'reports/a.txt', '@other/reports/a.txt', [cmd('grep status @other/reports/a.txt | head')]);
probe('Full path in a heredoc and /tmp cd', 'reports/a.pdf', '@other/reports/a.pdf', [cmd("cd @tmp && python3 - <<'EOF'\nf='@other/reports/a.pdf'\nEOF")], { dirs: ['@tmp'] });
probe('Command-local root reset shadows true path in both matchers', './src/a.ts', '@other/src/a.ts', [cmd('cat src/a.ts'), edit('@other/src/a.ts')]);
probe('Most recent absolute cd wins even when older file is named', 'src/a.ts', '@other/src/a.ts', [cmd('cd @other && cat src/a.ts'), cmd('cd @third && pwd')], { files: ['@third/src/a.ts'] });
probe('Unrelated project wins before the recorded absolute cd', 'src/a.ts', '@other/src/a.ts', [cmd('cd @other && cat src/a.ts')], { projects: ['@third'], files: ['@third/src/a.ts'] });
probe('Mobile rejects ../ traversing outside the workspace', '../other/src/a.ts', '@other/src/a.ts', [edit('@other/src/a.ts')], { files: ['@app/keep.txt'] });
probe('Mobile inline regex excludes at sign in an existing filename', 'units/tool@.service', '@app/units/tool@.service', [edit('@app/units/tool@.service')], { type: 'inline' });
probe('A repeated workspace prefix may hide an exact outside reference', 'app/src/a.ts', '@other/app/src/a.ts', [edit('@other/app/src/a.ts')], { files: ['@app/src/a.ts'] });
probe('Bare lookup ignores case when the only candidate differs', 'A.ts', '@other/A.ts', [edit('@other/A.ts')], { files: ['@app/dir/a.ts'] });
probe('A slash-qualified ambiguity exceeds the 25-candidate limit', 'src/a.ts', null,
  [edit('@app/p01/src/a.ts'), edit('@app/p26/src/a.ts')],
  { files: Array.from({length: 26}, (_, i) => '@app/p' + String(i + 1).padStart(2, '0') + '/src/a.ts') });
stack('Waiting or failed metadata preserves root in stack UI', 'docs/guide.md', null, [edit('@other/docs/guide.md')], { files: ['@other/docs/guide.md'], canRead: false });
stack('An empty Markdown label still allows a file chip', 'docs/guide.ts:12:3', '@other/docs/guide.ts', [edit('@other/docs/guide.ts')], { rootless: true, emptyLabel: true, parse: true });
old('Preview link whose file is outside workspace', 'appendix.md', '@other/report/appendix.md', [], { base: '@other/report', surface: 'Web preview metadata only' });
old('Workspace Markdown preview inline path roots at workspace', 'src/index.ts:4', '@app/src/index.ts', [], { type: 'inline', base: '@app/packages/a', surface: 'Web preview metadata only' });
old('Workspace Markdown preview explicit dot path roots at file', './src/index.ts', '@app/packages/a/src/index.ts', [], { type: 'inline', base: '@app/packages/a', surface: 'Web preview metadata only' });
old('Workspace Markdown preview explicit parent path roots at file', '../b/notes.md', '@app/docs/b/notes.md', [], { type: 'inline', base: '@app/docs/a', dirs: ['@app/docs/a'], surface: 'Web preview metadata only' });
old('Preview bare inline basename plus line roots at file', 'Makefile:12', '@other/report/Makefile', [], { type: 'inline', base: '@other/report', surface: 'Web preview metadata only' });

// Windows-only index behavior is independent of Linux fixture IO.
cases.push(
  { suite: '#20861', name: 'Windows drive command collection', ref: 'Docs/a.md', want: 'C:\\Work\\Docs\\a.md', items: [cmd('type "C:\\Work\\Docs\\a.md"')], windows: true },
  { suite: '#21927/#21928', name: 'Windows case folds duplicate spellings', ref: 'docs/guide.md#L12C3', want: 'C:\\Work\\Docs\\Guide.md', items: [search('C:\\Work\\Docs\\Guide.md', 'c:/work/docs/guide.md')], windows: true },
  { suite: '#21927/#21928', name: 'UNC shell operand', ref: 'docs/guide.md', want: '\\\\fixture-server\\share\\docs\\guide.md', items: [cmd('cd "\\\\fixture-server\\share" && cat docs\\guide.md')], windows: true },
);

const runGit = promisify(execFile);
const git = (cwd, ...args) => runGit('git', ['-C', cwd, ...args]);
const makeFile = file => {
  mkdirSync(dirname(file), { recursive: true });
  writeFileSync(file, 'synthetic fixture\n', { flag: 'w', mode: 0o600 });
};
function display(path, home) {
  return typeof path === 'string' ? path.replaceAll(home, '/fixture') : path;
}
function userOutcome(value, want) {
  if (want && sameFile(value.target, want) && ['file', 'directory'].includes(value.kind)) return 'correct';
  if (value.kind === 'file' || value.kind === 'directory') return 'wrong existing';
  if (value.route.startsWith('no-')) return 'no chip';
  if (!want && value.kind === 'missing') return 'stays unresolved';
  return 'dead end';
}
async function run(c, index) {
  const root = join(fixtures, 'scenarios', String(index + 1).padStart(2, '0'));
  const mapStrings = value => typeof value === 'string' ? value.replace(/(^|[^\w.@])@(?=[a-z])/g, (_, before) => before + root + '/') :
    Array.isArray(value) ? value.map(mapStrings) :
    value && typeof value === 'object' ? Object.fromEntries(Object.entries(value).map(([k, v]) => [k, mapStrings(v)])) : value;
  const example = mapStrings(c);
  // '@name' marks a path under the controlled fixture root in the declarative cases.
  // An '@' inside a word, as in 'tool@.service', is left alone.
  const cwd = c.rootless ? null : join(root, 'app');
  const app = join(root, 'app');
  const want = example.want;
  const items = example.items;
  mkdirSync(app, { recursive: true });
  if (example.worktrees || example.ignored) {
    if (kind(join(app, '.git')) !== 'directory') await git(app, 'init', '-q');
    if (example.ignored) makeFile(join(app, '.gitignore')), writeFileSync(join(app, '.gitignore'), example.ignored + '\n');
    for (const [index, worktree] of (example.worktrees ?? []).entries()) {
      mkdirSync(dirname(worktree), { recursive: true });
      if (kind(join(worktree, '.git')) !== 'file') await git(app, 'worktree', 'add', '--orphan', '-b', 'topic' + index, worktree);
    }
  }
  for (const directory of [...(example.projects ?? []), ...(example.dirs ?? [])]) mkdirSync(directory, { recursive: true });
  for (const file of [...(example.files ?? []), ...(want && !c.targetDirectory && !c.windows ? [want] : [])]) makeFile(file);
  if (want && c.targetDirectory) mkdirSync(want, { recursive: true });

  const context = items.map((item, index) => ({ sourceThreadId: 'fixture', sourceItemId: String(index), item }));
  const reply = { sourceThreadId: 'fixture', sourceItemId: 'reply', item: { type: 'assistant_message' } };
  const directories = agentRoots(context, reply).filter(dir => dir !== cwd);
  const authored = example.ref;
  const formType = c.type ?? 'link';
  const text = formType === 'inline' ? '`' + authored + '`' : (c.emptyLabel ? '[](' : '[file](') + authored + ')';
  const parsedForms = c.parse ? extract(text, cwd ?? undefined).flatMap(r => r.forms) : [];
  const form = c.parse ? parsedForms[0] : fixtureForm(authored, cwd ?? undefined, formType, example.base ?? cwd ?? undefined);
  const parsed = markdown.parseMarkdownFileLink(authored);
  const evidence = buildEvidence(items, c.windows ? 'C:\\Workspace' : cwd);
  const candidate = proposals(parsed?.path ?? authored, form?.meta?.filePath ?? null, c.windows ? 'C:\\Workspace' : cwd, evidence);
  const config = { cwd, projects: example.projects ?? [], directories, canRead: example.canRead };
  const data = form ? await resolveForm(form, config) : {
    preClickHref: null, preClickTooltip: null, web: { kind: 'missing', route: 'no-chip' },
    mobile: (await resolveForm(fixtureForm(authored, cwd ?? undefined, formType), config)).mobile,
  };
  const compact = {
    suite: c.suite, name: c.name, ref: display(authored, root), text: display(text, root),
    items: items.map(item => JSON.parse(JSON.stringify(item).replaceAll(root, '/fixture'))),
    want: display(want, root), projects: (example.projects ?? []).map(project => display(project, root)),
    files: (example.files ?? []).map(file => display(file, root)), dirs: (example.dirs ?? []).map(file => display(file, root)), worktrees: (example.worktrees ?? []).map(worktree => display(worktree, root)),
    cwd: display(cwd, root), base: display(example.base, root), ignored: c.ignored,
    preClick: display(data.preClickHref, root), tooltip: display(data.preClickTooltip, root),
    web: { outcome: c.windows ? 'Windows host not tested' : userOutcome(data.web, want), ...data.web, target: display(data.web.target, root) },
    mobile: { outcome: c.windows ? 'Windows host not tested' : c.surface ? 'web preview only' : userOutcome(data.mobile, want), ...data.mobile, target: display(data.mobile.target, root) },
    stack: display(candidate.stack.path, root), stackGate: display(candidate.stack.gated, root),
    ours: display(candidate.ours.path, root), oursGate: display(candidate.ours.gated, root),
    stackPaths: evidence.stackPaths.map(file => display(file, root)), oursPaths: evidence.oursPaths.map(file => display(file, root)),
    remote: c.remote, targetDirectory: c.targetDirectory, canRead: c.canRead,
  };
  return compact;
}

const results = [];
try {
  // homeForm cases cite '~/…' paths. The resolver infers a home directory from
  // the workspace path, and leaves '~' literal when it can't; neither is the
  // scenario directory, so their outcomes are not controlled.
  for (const [index, c] of cases.entries()) {
    const result = await run(c, index);
    results.push(c.homeForm ? { ...result, hostDependent: true } : result);
  }
  writeFileSync('synthetic-results.json', JSON.stringify(results, null, 2) + '\n');
  console.log('Synthetic scenarios completed:', results.length);
} finally { await runtime.dispose(); }
