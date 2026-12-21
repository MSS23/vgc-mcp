#!/usr/bin/env node
// Claude Code PreToolUse hook: refuses tool calls that could leak secrets, rewrite history,
// skip git hooks or destroy files outside this repo. Wired in .claude/settings.json.
//   stdin: hook JSON. Exit 0 = allowed. Exit 2 = denied (reason on stderr, decision JSON on stdout).
// It stops an agent's mistakes. It is not a sandbox: it cannot see inside a script file it is asked to run.
import { existsSync, readFileSync, realpathSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const WIN = process.platform === 'win32';
const HOME = os.homedir();
const ROOT = canon(path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..'));
const WRITABLE = [ROOT, path.join(HOME, '.t3', 'grokbot-briefs'), os.tmpdir()].map(canon);

const SHELLS = new Set(['sh', 'bash', 'zsh', 'dash', 'ksh']);
const POWERSHELLS = new Set(['powershell', 'pwsh']);
const EVALS = new Set(['eval', 'iex', 'invoke-expression', 'source', '.', 'trap']);
const INTERPRETERS = new Set(['node', 'python', 'python3', 'py', 'perl', 'ruby', 'php', 'bun', 'deno']);
const DOWNLOADERS = new Set(['curl', 'wget', 'iwr', 'irm', 'invoke-webrequest', 'invoke-restmethod']);
const DELETERS = new Set(['rm', 'remove-item', 'ri', 'rmdir', 'rd', 'del', 'erase']);
const SYSTEM = new Set(['format', 'diskpart', 'shutdown', 'format-volume', 'stop-computer', 'restart-computer']);
const CHDIRS = new Set(['cd', 'chdir', 'pushd', 'sl', 'set-location', 'push-location']);
const WRAPPERS = new Set(['sudo', 'env', 'command', 'builtin', 'exec', 'time', 'timeout', 'nice', 'nohup', 'xargs', 'start', 'start-process', 'rtk', 'setsid', 'stdbuf', 'winpty', 'wsl', 'coproc']);
const KEYWORDS = new Set(['if', 'then', 'elif', 'else', 'do', 'while', 'until', '!']);
const OPENERS = new Set(['if', 'while', 'until', 'for', 'case', 'select']);
const CLOSERS = new Set(['fi', 'done', 'esac']);
const TEXT_TOOLS = new Set(['grep', 'egrep', 'fgrep', 'rg', 'sed', 'awk', 'gawk', 'jq', 'echo', 'printf', 'findstr', 'select-string', 'sls']);
const CHECKED = new Set(['git', 'cmd', 'find', ...SHELLS, ...POWERSHELLS, ...EVALS, ...INTERPRETERS, ...DOWNLOADERS, ...DELETERS, ...SYSTEM]);

class Denied extends Error {}
const deny = (reason) => { throw new Denied(reason); };

// ---- paths ----

function canon(p) { // follow links, including for a path that does not exist yet
  if (/^[\\/]{2}/.test(p)) return p; // a network path: asking an unreachable server takes longer than the hook may
  const tail = [];
  while (!existsSync(p) && path.dirname(p) !== p) { tail.unshift(path.basename(p)); p = path.dirname(p); }
  try { p = realpathSync.native(p); } catch { /* unreadable: compare the path as written */ }
  return path.join(p, ...tail);
}

function resolvePath(p, cwd) {
  if (WIN) p = p.replace(/^\/([a-z])(?=\/|$)/i, '$1:/'); // Git Bash drive paths
  p = p.replace(/^~(?=[\\/]|$)/, () => HOME);
  if (cwd === null && !path.isAbsolute(p)) return null;
  return canon(path.resolve(cwd ?? ROOT, p));
}

function isInside(p, dir) {
  const rel = path.relative(dir, p);
  return !/^\.\.([\\/]|$)/.test(rel) && !path.isAbsolute(rel);
}

function globRegex(glob) { // null if it matches no name we look for. Scans by hand: a regex here can take minutes
  let source = '', chars = 0, classes = true;
  for (let i = 0; i < glob.length; i++) {
    const c = glob[i];
    if (c === '*') { if (!source.endsWith('.*')) source += '.*'; continue; }
    if (++chars > 40) return null; // needs more characters than any of the names has
    if (c === '?') { source += '.'; continue; }
    if (c === '[') {
      const not = glob[i + 1] === '!' || glob[i + 1] === '^';
      const from = i + (not ? 2 : 1);
      let end = from + (glob[from] === ']' ? 1 : 0), hasClass = false;
      while (end < glob.length && glob[end] !== ']') {
        const close = classes && glob[end] === '[' && glob[end + 1] === ':' ? glob.indexOf(':]', end + 2) : 0; // [:alpha:]
        if (close < 0) classes = false;
        if (close > 0) { hasClass = true; end = close + 2; } else end++;
      }
      if (end < glob.length) {
        source += hasClass ? '.' : `[${not ? '^' : ''}${glob.slice(from, end).replace(/[\\\]^[]/g, '\\$&')}]`;
        i = end;
        continue;
      }
    }
    source += /\w|\s/.test(c) ? c : `\\${c}`;
  }
  try { return new RegExp(`^${source}$`, 's'); } catch { return null; }
}

const DOT_SECRETS = ['.env', '.env.local', '.env.development', '.env.production', '.env.test', '.npmrc', '.netrc'];
const SECRETS = ['.env', '.npmrc', '.netrc', 'server.pem', 'server.key', 'id_rsa', 'id_ed25519', 'credentials.json', ...['json', 'yaml', 'yml', 'toml', 'txt'].map((x) => `secrets.${x}`)];
const ORDINARY = ['readme', 'index', 'keyboard', 'package', 'config', 'server', 'test_x', 'data', 'doc', 'dev', 'v19']
  .flatMap((stem) => ['', '.md', '.json', '.yaml', '.yml', '.toml', '.txt', '.py', '.js', '.ts'].map((x) => stem + x));

// A wildcard that starts with a dot is refused if it can match a secret file. Any other one (*.json, src/*, *) is
// refused only if it is aimed at secrets, that is, it matches one and no ordinary file name.
function globMatchesSecret(name) {
  if (!/[*?[]/.test(name)) return false;
  const re = globRegex(name);
  const hits = (names) => names.some((s) => re.test(s));
  return !!re && (name.startsWith('.') ? hits(DOT_SECRETS) : hits(SECRETS) && !hits(ORDINARY));
}

function denySecret(p, globs = true) { // globs: `p` may be a pattern, not only a literal path
  const name = p.split(/[\\/]/).pop().toLowerCase().replace(/::?\$data$/, '').replace(/[. ]+$/, '');
  if (/^\.env\.(example|sample|template|schema|defaults)$/.test(name)) return;
  if (/^\.env($|[.*?[])/.test(name)
    || /^.+\.(pem|key)$/.test(name)
    || /^id_(rsa|ed25519)/.test(name)
    || /^(credentials\.json|\.npmrc|\.netrc|secrets\..+)$/.test(name)
    || (globs && globMatchesSecret(name))) {
    deny(`access to a secret file (${p}). Use .env.example for variable names, or ask the user.`);
  }
}

function braces(word) { // a{b,c} -> ab ac, a{1..3} -> a?*
  word = word.replace(/\{\w+\.\.\w+(\.\.\w+)?\}/g, '?*');
  if ((word.match(/\{/g) ?? []).length > 4) return [word]; // JSON, not a path; also bounds the expansion
  const m = /^(.*?)\{([^{}]*,[^{}]*)\}(.*)$/s.exec(word);
  return m ? m[2].split(',').flatMap((x) => braces(m[1] + x + m[3])) : [word];
}

// ---- shell parsing (Bash, or PowerShell/cmd when `ps`) ----
// A command is { words, raw, seen, redirs, subs, sinks, bodies, op, piped }: `raw` keeps bash backslashes (Windows
// paths), `seen` hides quoted wildcards, which the shell does not expand (a grep pattern, not a file name),
// `subs` are nested command lists, `sinks` are those in >( ), `bodies` are here-documents, `op` is the operator
// before it, `piped` = its input comes from a pipe, directly or through the { } or loop it is in.

function parse(src, ps, start = 0, close = '') {
  const cmds = [];
  const esc = ps ? '`' : '\\';
  let i = start, cur, word = null, raw = null, seen = null, redir = false, quoted = false, heredocs = [];
  const groups = []; // open { }, if, loops: is each one fed by a pipe?

  const fresh = (op, piped) => { cur = { words: [], raw: [], seen: [], redirs: [], subs: [], sinks: [], bodies: [], op, piped: piped || groups.some(Boolean) }; };
  const add = (cooked, written = cooked, visible = cooked) => { word = (word ?? '') + cooked; raw = (raw ?? '') + written; seen = (seen ?? '') + visible; };
  const addQuoted = (cooked, written = cooked) => add(cooked, written, cooked.replace(/[*?[]/g, '\0'));
  const endWord = () => {
    if (word !== null) {
      if (redir) cur.redirs.push(word); else { cur.words.push(word); cur.raw.push(raw); cur.seen.push(seen); }
      redir = false;
    }
    word = raw = seen = null; quoted = false;
  };
  const endCmd = (op = ';') => {
    endWord();
    let piped = op === '|';
    if (cur.words.length || cur.redirs.length || cur.subs.length || cur.sinks.length) {
      cmds.push(cur);
      const first = cur.words.find((w) => !/^(then|do|else|!|time)$/.test(w));
      if (!ps && OPENERS.has(first)) groups.push(cur.piped);
      else if (!ps && CLOSERS.has(first)) groups.pop();
    } else { piped ||= cur.piped; op = cur.op; } // nothing since the last operator: that one still counts
    redir = false;
    fresh(op, piped);
  };
  const nested = (from, closer, into = cur.subs) => { const r = parse(src, ps, from, closer); into.push(r.cmds); i = r.end; };
  const backtick = () => {
    let end = i + 1;
    while (end < src.length && src[end] !== '`') end += src[end] === '\\' ? 2 : 1;
    cur.subs.push(parse(src.slice(i + 1, end).replace(/\\([`$\\])/g, '$1'), ps).cmds);
    add('$('); i = end;
  };
  const doubleQuoted = () => { // from the opening quote to the closing one
    add('');
    for (i++; i < src.length; i++) {
      const c = src[i], next = src[i + 1];
      if (c === '"') { if (ps && next === '"') { add('"'); i++; continue; } break; }
      if (c === esc && next !== undefined) { i++; if (next !== '\n') addQuoted(ps || '"\\$`'.includes(next) ? next : c + next); }
      else if (c === '$' && next === '(') { add('$('); nested(i + 2, ')'); }
      else if (c === '`') backtick();
      else addQuoted(c);
    }
  };
  const readHeredocs = () => { // from the newline that ends the << line to the one that ends the last terminator
    for (const { cmd, tag, tabs, literal } of heredocs) {
      const lines = [];
      let at = i, found = false;
      while (at < src.length && !found) {
        const nl = src.indexOf('\n', at + 1);
        const line = src.slice(at + 1, nl < 0 ? src.length : nl).replace(/\r$/, '');
        at = nl < 0 ? src.length : nl;
        found = (tabs ? line.replace(/^\t+/, '') : line) === tag;
        if (!found) lines.push(line);
      }
      if (!found) continue; // not a here-document after all (1 << 2): check what follows as commands
      i = at;
      const body = lines.join('\n');
      cmd.bodies.push(body);
      if (!literal) for (const m of body.matchAll(/\$\(/g)) cmd.subs.push(parse(body, ps, m.index + 2, ')').cmds);
    }
    heredocs = [];
  };

  fresh('', false);
  for (; i < src.length; i++) {
    const c = src[i], next = src[i + 1];
    if (close && c === close) break;
    if (c === esc) {
      if (next === '\r' && src[i + 2] === '\n') i += 2;
      else if (next === '\n') i++;
      else if (next !== undefined) { addQuoted(next, ps ? next : c + next); i++; }
    } else if (!ps && c === '$' && next === "'") { // $'...' with C escapes
      quoted = true; add('');
      for (i += 2; i < src.length && src[i] !== "'"; i++) {
        const m = /^\\(?:x([0-9a-f]{1,2})|([0-7]{1,3})|(.))/is.exec(src.slice(i, i + 4));
        if (!m) { addQuoted(src[i]); continue; }
        addQuoted(m[3] ? { n: '\n', t: '\t' }[m[3]] ?? m[3] : String.fromCharCode(m[1] ? parseInt(m[1], 16) : parseInt(m[2], 8)));
        i += m[0].length - 1;
      }
    } else if (!ps && c === '$' && next === '"') { /* $"..." is "..." */
    } else if (ps && c === '<' && next === '#') { // block comment
      const end = src.indexOf('#>', i);
      i = end < 0 ? src.length : end + 1;
    } else if (c === "'") {
      quoted = true; add('');
      for (i++; i < src.length && src[i] !== "'"; i++) addQuoted(src[i]);
    } else if (c === '"') { quoted = true; doubleQuoted(); }
    else if (ps && c === '@' && /^["']\r?\n/.test(src.slice(i + 1, i + 4))) { // here-string
      const end = src.indexOf(`\n${next}@`, i + 2);
      addQuoted(src.slice(i + 2, end < 0 ? src.length : end));
      i = end < 0 ? src.length : end + 2;
    } else if (c === '`') backtick();
    else if (c === '$' && next === '(') { add('$('); nested(i + 2, ')'); }
    else if (ps && c === '$' && next === '{') { add('${'); i++; }
    else if ((c === '<' || c === '>') && next === '(') { endWord(); redir = false; nested(i + 2, ')', c === '>' ? cur.sinks : cur.subs); }
    else if (c === '<' || c === '>') {
      if (word !== null && !quoted && /^(\d+|&|\*)$/.test(word)) word = raw = seen = null; // 2> &>
      endWord();
      const here = !ps && /^<<(-?)[ \t]*(?:'([^'\n]+)'|"([^"\n]+)"|(\\?)([\w.-]+))/.exec(src.slice(i, i + 200));
      if (here) {
        heredocs.push({ cmd: cur, tag: here[2] ?? here[3] ?? here[5], tabs: !!here[1], literal: !here[5] || !!here[4] });
        i += here[0].length - 1;
      } else {
        while (src[i + 1] && '<>&|'.includes(src[i + 1])) i++;
        redir = true;
      }
    } else if (c === '(') { endWord(); nested(i + 1, ')'); }
    else if (ps && c === '{') { endWord(); nested(i + 1, '}'); }
    else if (c === '\n') { endCmd(); if (heredocs.length) readHeredocs(); }
    else if (/\s/.test(c)) endWord();
    else if (c === '#' && word === null) { while (i + 1 < src.length && src[i + 1] !== '\n') i++; }
    else if (c === '&' && next === '>') { endWord(); add('&'); }
    else if (c === '|') { const or = next === '|'; endCmd(or ? '||' : '|'); if (or || next === '&') i++; }
    else if (c === '&') { const and = next === '&'; endCmd(and ? '&&' : '&'); if (and) i++; }
    else if (c === ';' || c === ')') endCmd();
    else if (!ps && c === '{' && word === null && /\s/.test(next ?? ' ')) { endCmd(); groups.push(cur.piped); } // { group; }
    else if (!ps && c === '}' && word === null && /[\s;&|)<>]/.test(next ?? ' ')) { endCmd(); groups.pop(); cur.piped = groups.some(Boolean); }
    else if (ps && c === ',') endWord();
    else add(c);
  }
  endCmd();
  return { cmds, end: i };
}

const baseName = (w = '') => w.split(/[\\/]/).pop().toLowerCase().replace(/\.(exe|com|cmd|bat)$/, '');

// The command that really runs: skips keywords, VAR=x assignments and wrappers such as sudo or xargs.
function program(cmd) {
  const words = [...cmd.words], raw = [...cmd.raw];
  let n = 0, viaXargs = false;
  for (;;) {
    if (/^\$[\w:.]+$/.test(words[n]) && /^\+?=/.test(words[n + 1])) n++; // PowerShell: $x = command
    const assigned = /^(?:\$[\w:.]+)?\+?=(.*)$/s.exec(words[n] ?? '');
    if (assigned?.[1]) { words[n] = raw[n] = assigned[1]; continue; }
    if (assigned) { n++; continue; }
    const w = baseName(words[n]);
    if (KEYWORDS.has(w) || /^\w+\+?=/.test(words[n])) { n++; continue; }
    if (!WRAPPERS.has(w)) break;
    let k = n + 1;
    while (k < words.length && !CHECKED.has(baseName(words[k])) && !WRAPPERS.has(baseName(words[k]))
      && (/^(-|\w+=|[\d.]+[smhd]?$)/.test(words[k]) || words[k - 1].startsWith('-'))) k++;
    viaXargs ||= w === 'xargs';
    n = k;
  }
  // Windows command paths lose their backslashes in unquoted bash, so read the name as written.
  return { words: words.slice(n), raw: raw.slice(n), name: baseName(/^[a-z]:/i.test(raw[n]) ? raw[n] : words[n]), viaXargs };
}

// ---- rules ----

function downloads(cmd) {
  return DOWNLOADERS.has(program(cmd).name)
    || cmd.words.some((w) => /downloadstring/i.test(w))
    || cmd.subs.some((list) => list.some(downloads));
}

// Options of `git commit` that take the next word as their value (-am, -F, --author, ...).
const COMMIT_VALUE = /^(-[^-mFCctSu]*[mFCct]|--(message|file|template|author|date|cleanup|trailer|fixup|squash|reuse-message|reedit-message|pathspec-from-file))$/;
const GIT_MESSAGE = /^(-[^-mFCctSusX]*m|--message)$/;
const GIT_MESSAGE_ATTACHED = /^(-[^-mFCctSusX]*m|--message=)./s;
const GH_TEXT = /^(-b|--body|-t|--title|--notes)$/;

const gitSub = (words) => { // index of the subcommand
  let n = 1;
  while (words[n]?.startsWith('-')) n += /^(-C|-c|--git-dir|--work-tree|--namespace|--config-env|--attr-source)$/.test(words[n]) ? 2 : 1;
  return n;
};

// Positions of words that are prose (a commit message, a PR body), so naming a file there is not access.
// Only subcommands known to take prose count: `git show -m` and `git diff -b` are followed by files.
function proseAt({ name, words }) {
  let from, text;
  if (name === 'git') {
    const n = gitSub(words), next = words[n + 1] ?? '';
    const takesText = /^(commit|tag|merge)$/.test(words[n]) || (words[n] === 'notes' && /^(add|append)$/.test(next))
      || (words[n] === 'stash' && /^(-.*|push|save)$/.test(next));
    if (takesText) [from, text] = [n + 1, GIT_MESSAGE];
  } else if (name === 'gh' && /^(pr|issue|release)$/.test(words[1]) && /^(create|edit|comment|review|merge)$/.test(words[2])) [from, text] = [3, GH_TEXT];
  const at = new Set();
  for (let k = from ?? words.length; k < words.length && words[k] !== '--'; k++) {
    if (text.test(words[k])) at.add(++k);
    else if (name === 'git' && GIT_MESSAGE_ATTACHED.test(words[k])) at.add(k);
    else if (name === 'git' && COMMIT_VALUE.test(words[k])) k++;
  }
  return at;
}

function checkGit(words) {
  const skips = "skips the repo's hooks. Fix what the hook reports instead.";
  const n = gitSub(words), sub = words[n], args = words.slice(n + 1);
  if (words.slice(1, n).some((w) => /^(--config-env=)?core\.hookspath=/i.test(w))) deny(`git with another core.hooksPath ${skips}`);
  if (sub === 'config') {
    const at = args.findIndex((w) => /^core\.hookspath$/i.test(w));
    if (at >= 0 && ((args[at + 1] ?? '.githooks') !== '.githooks' || args.some((w) => /^(--)?unset/.test(w)))) deny(`changing core.hooksPath ${skips}`);
  }
  if (sub === 'push' && args.some((w) => /^(\+|--mirror$)/.test(w))) deny('force push rewrites shared history. Push normally, or ask the user.');
  for (let k = 0; k < args.length && args[k] !== '--'; k++) {
    const w = args[k];
    if (/^--no-veri?f?y?$/.test(w) || (sub === 'commit' && /^-[^-mFCctSu]*n/.test(w))) deny(`git ${sub} ${w} ${skips}`);
    if (sub === 'push' && /^(--force$|--force-w|-[^-o]*f)/.test(w)) deny('force push rewrites shared history. Push normally, or ask the user.');
    if (sub === 'reset' && /^--har?d?$/.test(w)) deny('git reset --hard discards uncommitted work. Use git stash or git restore <file>.');
    if (sub === 'commit' && COMMIT_VALUE.test(w)) k++;
  }
}

function checkDelete({ name, words, raw, viaXargs }, dirs, computed = false) {
  const args = words.slice(1);
  const dosSwitch = (w) => name !== 'rm' && /^(\/{1,2}[a-z])+$/i.test(w);
  const recursive = args.some((w) => /^(--r(e.*)?|-r(e(c(u(r(se?)?)?)?)?)?(:.*)?)$/i.test(w)
    || (name === 'rm' && /^-[dfiv]*r[dfivr]*$/i.test(w))
    || (dosSwitch(w) && /s/i.test(w)));
  if (!recursive) return;
  const targets = args.flatMap((w, k) => (w.startsWith('-') || dosSwitch(w) || /^-(ea|erroraction|include|exclude|filter)$/i.test(args[k - 1] ?? '') ? [] : [w, raw[k + 1]]));
  if (viaXargs || computed || !targets.length) deny('recursive delete whose targets come from a pipe or another command cannot be checked. Name the paths.');
  for (const written of targets.flatMap(braces)) {
    const target = written.replace(/^\$(\{PWD\}|PWD)(?=[\\/]|$)/i, '.').replace(/^\$(\{CLAUDE_PROJECT_DIR\}|CLAUDE_PROJECT_DIR)(?=[\\/]|$)/, () => ROOT);
    if (/[$%]|[*?[].*\.\.|\{[^}]*,/.test(target)) deny(`recursive delete of ${written} cannot be checked. Write the path out.`);
    // A wildcard is judged by the folder it expands in; one that matches everything counts as the folder itself.
    const wild = target.search(/[*?[]/);
    const cut = wild < 0 ? target.length : target.slice(0, wild).search(/[^\\/]*$/);
    const parts = target.slice(cut).split(/[\\/]/); // from the first wildcard on
    const canBe = (part, name) => /^[.[]/.test(part) && /[*?[]/.test(part) && globRegex(part.toLowerCase())?.test(name);
    if (parts.slice(0, -1).some((part) => canBe(part, '..'))) deny(`recursive delete of ${written} can reach the parent folder.`);
    for (const dir of dirs) {
      const p = resolvePath(target.slice(0, cut) || '.', dir);
      if (p === null) deny(`recursive delete of ${written}: the current folder is unknown. Use an absolute path.`);
      if (!isInside(p, ROOT)) deny(`recursive delete outside the repo (${written}${dirs.length > 1 ? ', if an earlier cd did not run' : ''}). Use an absolute path in the repo, or ask the user.`);
      const rel = path.relative(ROOT, p);
      if (rel === '' && (wild < 0 || /^\.?\*+(\.\*)?$/.test(target.slice(cut)))) deny(`recursive delete of the whole repo (${written}).`);
      if (/^\.git([\\/]|$)/i.test(rel) || (rel === '' && canBe(parts[0], '.git'))) deny(`recursive delete of git data (${written}).`);
    }
  }
}

function checkWords(cmd, prog) {
  const skipped = cmd.words.length - prog.words.length; // keywords and wrappers before the program
  const prose = proseAt(prog);
  const check = (word, globs) => braces(word).forEach((w) => {
    const pieces = [w, ...w.split(/[=:@,{}]/)]; // --file=.env, HEAD:.env
    const cluster = /^-[a-z0-9]+/i.exec(w)?.[0].length ?? 0;
    // -F.env, -aF.env: any letter may take the rest as its value. No secret name starts with more than 11 letters.
    for (let k = Math.max(2, cluster - 11); k <= cluster; k++) pieces.push(w.slice(k));
    pieces.forEach((p) => denySecret(p, globs));
  });
  const text = TEXT_TOOLS.has(prog.name) || cmd.words.some((w) => /^-[ci]?(replace|split|(not)?(match|like))$/i.test(w)); // PowerShell operators
  cmd.words.forEach((w, k) => {
    if (prose.has(k - skipped)) return;
    [w, cmd.raw[k]].forEach((x) => check(x, !text));
    if (text) check(cmd.seen[k], true);
  });
  cmd.redirs.forEach((w) => check(w, true));
}

function checkCode(code) { // inline python/node source: only quoted file names count, not process.env
  for (const m of code.matchAll(/(["'`])((?:(?!\1)[^\n])*)\1/g)) denySecret(m[2], !/(^|[\\/])\.[*?+][^\\/]*$/.test(m[2])); // '.*' is a regex here
}

const union = (a, b) => {
  const all = [...new Set([...a, ...b])];
  return all.length > 32 ? [null] : all;
};

// `dirs`: every folder the commands might run in (null = unknown), because a cd can fail, be skipped or run in a
// subshell. `input`: what a pipe feeds this list ({ fed: a download, said: literal text }). Returns the folders after it.
function checkCommands(cmds, dirs, ps, input = { fed: false, said: [] }) {
  let { fed, said } = input;
  let sure = null; // the folder while `cd x && ...` proves the cd worked
  for (const cmd of cmds) {
    if (!cmd.piped) ({ fed, said } = input);
    if (cmd.op !== '&&') sure = null;
    const here = sure ?? dirs;
    const prog = program(cmd);
    const { words, raw, name } = prog;
    const rest = (from) => (raw.length - from === 1 ? raw[from] : raw.slice(from).map((w) => (/[\s&]/.test(w) ? `"${w}"` : w)).join(' '));

    const runsInput = SHELLS.has(name) || POWERSHELLS.has(name) || EVALS.has(name) || name === 'cmd'
      || (INTERPRETERS.has(name) && words.slice(1).every((w) => w.startsWith('-') && !/^(-[a-z]*[cmep]|--(eval|print)\b)/.test(w))); // no script named
    if (runsInput && (fed || cmd.subs.some((list) => list.some(downloads)))) deny('piping a download into a shell runs unreviewed code. Download it, read it, then run it.');
    if (runsInput) said.forEach((text) => (INTERPRETERS.has(name) ? checkCode(text) : checkText(text, here, ps || !SHELLS.has(name))));

    checkWords(cmd, prog);
    for (const list of cmd.subs) {
      const after = checkCommands(list, here, ps, { fed, said });
      if (ps) dirs = union(dirs, after); // a PowerShell block shares the caller's folder
    }
    fed ||= downloads(cmd);
    for (const list of cmd.sinks) checkCommands(list, here, ps, { fed, said });

    const env = cmd.words.findIndex((w) => baseName(w) === 'env');
    const split = env < 0 ? -1 : cmd.words.findIndex((w, k) => k > env && /^(-[iv0]*S|--split-string)/.test(w));
    if (split > 0) checkText([cmd.words[split].replace(/^(-[iv0]*S|--split-string=?)/, ''), ...cmd.words.slice(split + 1)].join(' '), here, ps); // env -S 'command'

    if (name === 'git') checkGit(words);
    if (SYSTEM.has(name)) deny(`${name} is a system command. Ask the user to run it.`);
    if (DELETERS.has(name)) checkDelete(prog, here, cmd.subs.length > 0);
    if (INTERPRETERS.has(name)) [...words.slice(1), ...cmd.bodies, ...cmd.redirs].forEach(checkCode);

    if (SHELLS.has(name)) {
      const c = words.findIndex((w, k) => k > 0 && /^-[a-z]*c[a-z]*$/i.test(w));
      for (const text of [...(c > 0 ? words.slice(c + 1) : []), ...cmd.bodies, ...cmd.redirs]) checkText(text, here, false);
    } else if (POWERSHELLS.has(name)) {
      if (words.some((w) => /^[-/]e(c|n[a-z]*)?$/i.test(w))) deny('an encoded PowerShell command cannot be checked. Write it out.');
      const c = words.findIndex((w) => /^[-/]c(wa|o(m(m(a(nd?|ndwithargs)?)?)?)?)?$/i.test(w));
      const first = words.findIndex((w, k) => k > 0 && !w.startsWith('-'));
      if (c > 0) checkText(rest(c + 1), here, true);
      else if (first > 0 && !words.some((w) => /^[-/]f(ile?)?$/i.test(w))) checkText(rest(first), here, true);
      cmd.bodies.forEach((b) => checkText(b, here, true));
    } else if (name === 'cmd') {
      const run = /^(?:\/{1,2}[abd-jl-z](?::\w+)?)*\/{1,2}[ck](.*)$/is; // /c, /s/c, /c"dir"
      const c = words.findIndex((w, k) => k > 0 && run.test(w));
      // cmd needs no space before a switch: rd/s/q
      if (c > 0) checkText(`${run.exec(raw[c])[1]} ${rest(c + 1)}`.replace(/(?<![\w\\/.-])(rd|rmdir|del|erase|format|shutdown)(?=\/)/gi, '$1 '), here, true);
    } else if (EVALS.has(name)) {
      const first = words.findIndex((w, k) => k > 0 && !w.startsWith('-'));
      if (first > 0) dirs = union(dirs, checkText(words.slice(first).join(' '), here, ps)); // runs in this shell, so its cd counts
    } else if (name === 'find') {
      const args = words.slice(1).filter((w) => !/^-[HLP]$/.test(w));
      const end = args.findIndex((w) => /^[-(!]/.test(w));
      const roots = end < 0 ? args : args.slice(0, end);
      for (const root of roots.length ? roots : ['.']) {
        const found = `${root}/found`;
        if (words.includes('-delete')) checkDelete({ name: 'rm', words: ['rm', '-r', found], raw: ['rm', '-r', found] }, here);
        words.forEach((w, k) => {
          if (!/^-(exec|ok)(dir)?$/.test(w)) return;
          const run = words.slice(k + 1).map((x) => x.replace('{}', found));
          checkCommands([{ words: run, raw: run, seen: run, redirs: [], subs: [], sinks: [], bodies: [], op: '', piped: false }], here, ps);
        });
      }
    }

    // Literal text this command passes on, in case a shell reads it.
    if (/^(echo|printf|write-output)$/.test(name)) {
      const args = words.slice(1).map((w) => w.replace(/\\n/g, '\n'));
      said = [...args, args.filter((w) => !/^-[neE]+$/.test(w)).join(' ')];
    } else if (cmd.bodies.length) said = cmd.bodies;
    else if (ps && cmd.words.length === 1) said = cmd.words;

    if (CHDIRS.has(name)) {
      const k = words.findIndex((w, j) => j > 0 && !/^-./.test(w));
      const to = k < 0 ? '~' : /^[a-z]:/i.test(raw[k]) ? raw[k] : words[k];
      const next = here.map((dir) => (/[$%]|^-$/.test(to) ? null : resolvePath(to, dir)));
      dirs = union(dirs, next);
      sure = cmd.piped || cmd.op === '||' || cmd.words[0] === '!' ? null : next;
    } else if (name === 'popd' || name === 'pop-location') dirs = union(dirs, [null]);
  }
  return dirs;
}

function checkText(text, dirs, ps) { return checkCommands(parse(text, ps).cmds, dirs, ps); }

const isObject = (v) => typeof v === 'object' && v !== null && !Array.isArray(v);
const need = (ok, what) => { if (!ok) throw new Error(`malformed hook input: ${what}`); };

function check(call) {
  need(isObject(call), 'not an object');
  const { tool_name: tool, tool_input: input, cwd } = call;
  need(typeof tool === 'string' && tool, 'tool_name');
  need(isObject(input), 'tool_input');
  need(cwd === undefined || typeof cwd === 'string', 'cwd');
  const from = cwd ? resolvePath(cwd, ROOT) : ROOT;
  if (tool === 'Bash' || tool === 'PowerShell') {
    need(typeof input.command === 'string', 'command');
    checkText(input.command, [from], tool === 'PowerShell');
  } else if (['Read', 'Edit', 'Write', 'MultiEdit', 'NotebookEdit'].includes(tool)) {
    const files = [input.file_path, input.notebook_path].filter((f) => f !== undefined);
    need(files.length && files.every((f) => typeof f === 'string' && f), 'file path');
    for (const file of files) {
      const p = resolvePath(file, from);
      denySecret(file, false);
      denySecret(p, false); // where a link leads
      if (tool !== 'Read' && !WRITABLE.some((dir) => isInside(p, dir))) deny(`${tool} outside the repo (${file}). Allowed: the repo, ~/.t3/grokbot-briefs and the temp folder.`);
    }
  }
}

try {
  const input = readFileSync(0, 'utf8').replace(/^\uFEFF/, '');
  // A hook that reaches its own timeout (15 s in settings.json) does not block the call, so give up, and refuse, first.
  globalThis.runCheck = () => check(JSON.parse(input));
  vm.runInThisContext('runCheck()', { timeout: 6000 });
} catch (e) {
  // Fail closed: a call this hook cannot read is refused too.
  const reason = `safety-guard: ${e instanceof Denied ? e.message : `could not check this call (${e.message})`}`;
  process.stdout.write(JSON.stringify({ hookSpecificOutput: { hookEventName: 'PreToolUse', permissionDecision: 'deny', permissionDecisionReason: reason } }));
  process.stderr.write(`${reason}\n`);
  process.exitCode = 2;
}
