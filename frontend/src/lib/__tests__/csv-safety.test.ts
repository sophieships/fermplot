import { readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { formulaSafe } from '../csv-safety';

const cells: { cell: string; prefixed: boolean }[] = JSON.parse(
  readFileSync(
    path.resolve(__dirname, '../../../../docs/contracts/fixtures/csv-formula-cells.json'),
    'utf8'
  )
);

describe('formulaSafe', () => {
  it.each(cells)('agrees with the server on $cell', ({ cell, prefixed }) => {
    expect(formulaSafe(cell)).toBe(prefixed ? `'${cell}` : cell);
  });
});
