import { readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { DEFAULT_QUALITY_FILTER, DIAGNOSTIC_QUALITY_FILTER, qualityParam } from '../quality';
import type { Quality } from '../validation/common.schema';

const rows: { quality: Quality; in_default_read: boolean }[] = JSON.parse(
  readFileSync(
    path.resolve(__dirname, '../../../../docs/contracts/fixtures/quality-default-read.json'),
    'utf8'
  )
);

describe('default quality filter', () => {
  it.each(rows)('agrees with the server on whether a default read holds $quality', (row) => {
    expect(DEFAULT_QUALITY_FILTER.includes(row.quality)).toBe(row.in_default_read);
  });

  it('asks for the default set in canonical order', () => {
    expect(qualityParam(DEFAULT_QUALITY_FILTER)).toBe(
      rows
        .filter((row) => row.in_default_read)
        .map((row) => row.quality)
        .join(',')
    );
  });

  it('asks for every quality in the table for the diagnostic read', () => {
    expect(qualityParam(DIAGNOSTIC_QUALITY_FILTER)).toBe(rows.map((row) => row.quality).join(','));
  });
});
