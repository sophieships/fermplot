import { mkdir, rename, writeFile } from 'node:fs/promises';
import openapiTS, { astToString } from 'openapi-typescript';

const snapshot = new URL('../../docs/contracts/fixtures/golden/openapi.json', import.meta.url);
const output = new URL('../src/lib/api/generated/openapi.d.ts', import.meta.url);

const types = astToString(await openapiTS(snapshot, { defaultNonNullable: false }));
await mkdir(new URL('.', output), { recursive: true });
// `make ci` lanes generate while another lane's tsc reads; a rename never exposes a partial file.
const staging = new URL(`openapi.d.ts.${process.pid}.tmp`, output);
await writeFile(staging, types);
await rename(staging, output);
