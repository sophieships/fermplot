import { readFileSync } from 'node:fs';

const allowlistFile = new URL('../internal-mock-allowlist.txt', import.meta.url);

/** Parses `<path> <count>` lines, sorted by path, into a record. */
export function parseAllowlist(text) {
  const allowed = {};
  let previous = '';
  for (const line of text.split('\n')) {
    if (!line || line.startsWith('#')) continue;
    const [, path, count] = /^(\S+) ([1-9]\d*)$/.exec(line) ?? [];
    if (!path) throw new Error(`Malformed internal-mock allowlist line: ${line}`);
    if (path <= previous) throw new Error(`Internal-mock allowlist is not sorted at ${path}`);
    allowed[path] = Number(count);
    previous = path;
  }
  return allowed;
}

export function readAllowlist() {
  return parseAllowlist(readFileSync(allowlistFile, 'utf8'));
}
