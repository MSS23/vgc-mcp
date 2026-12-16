#!/usr/bin/env node
// Repo-side shim: run a heavy command under Manraj's machine-wide lock when fleet-ops is installed,
// otherwise run it directly (CI runners elsewhere, other machines).
// Usage in package.json: "check": "node scripts/with-heavy-lock.mjs node scripts/check.mjs"
import { existsSync } from 'node:fs';
import { spawn } from 'node:child_process';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const cmd = process.argv.slice(2);
const ops = process.env.FLEET_OPS || (process.env.USERPROFILE ? path.join(process.env.USERPROFILE, 'Documents', 'fleet-ops') : '');
const lock = ops ? path.join(ops, 'heavy-lock.mjs') : '';
if (process.env.FLEET_HEAVY_LOCK_HELD !== '1' && lock && existsSync(lock)) {
  const { withHeavyLock } = await import(pathToFileURL(lock).href);
  process.exit(await withHeavyLock(cmd));
} else {
  const child = spawnCmd(cmd, { stdio: 'inherit', env: { ...process.env, FLEET_HEAVY_LOCK_HELD: '1' } });
  child.on('exit', (code, signal) => process.exit(code ?? (signal ? 1 : 0)));
}

function q(a) { return /[\s&()^|<>"]/.test(a) ? '"' + a.replace(/"/g, '\\"') + '"' : a; }
function spawnCmd(cmd, opts) {
  if (/^node(\.exe)?$/i.test(cmd[0])) return spawn(process.execPath, cmd.slice(1), { ...opts, shell: false });
  return spawn(cmd.map(q).join(' '), [], { ...opts, shell: true });
}
