import { createHash } from 'node:crypto';
import { mkdir, open, readFile, rename, writeFile } from 'node:fs/promises';

const snapshot = new URL('../../docs/contracts/fixtures/golden/openapi.json', import.meta.url);
const output = new URL('../src/lib/api/generated/openapi.d.ts', import.meta.url);
const generator = new URL('../node_modules/openapi-typescript/package.json', import.meta.url);

// This script is an input because it holds the generator options.
const hash = createHash('sha256');
for (const input of [snapshot, new URL(import.meta.url), generator]) {
  hash.update(await readFile(input)).update('\0');
}
const header = `// inputs sha256:${hash.digest('hex')}\n`;

async function isCurrent() {
  let file;
  try {
    file = await open(output);
  } catch (error) {
    if (error.code === 'ENOENT') return false;
    throw error;
  }
  try {
    const { buffer, bytesRead } = await file.read(Buffer.alloc(header.length), 0, header.length, 0);
    return buffer.toString('utf8', 0, bytesRead) === header;
  } finally {
    await file.close();
  }
}

if (!(await isCurrent())) {
  const { default: openapiTS, astToString } = await import('openapi-typescript');
  const types = astToString(await openapiTS(snapshot, { defaultNonNullable: false }));
  await mkdir(new URL('.', output), { recursive: true });
  // `make ci` lanes generate while another lane's tsc reads; a rename never exposes a partial file.
  const staging = new URL(`openapi.d.ts.${process.pid}.tmp`, output);
  await writeFile(staging, header + types);
  await rename(staging, output);
}
