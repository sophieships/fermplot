import { describe, expect, it } from 'vitest';
import { RunComparisonRequestSchema, RunUpdateSchema } from '../runs.schema';

const runAId = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';

describe('RunComparisonRequestSchema', () => {
  it('defaults compatibility mode to warn', () => {
    expect(
      RunComparisonRequestSchema.parse({
        series_representation: 'acquisition-v2',
        run_ids: [runAId],
      }).compatibility_mode
    ).toBe('warn');
  });

  it('rejects invalid run ids and unsupported quality values', () => {
    expect(() =>
      RunComparisonRequestSchema.parse({
        series_representation: 'acquisition-v2',
        run_ids: ['run-a'],
      })
    ).toThrow(/Invalid GUID/);

    expect(() =>
      RunComparisonRequestSchema.parse({
        series_representation: 'acquisition-v2',
        run_ids: [runAId],
        quality: ['questionable'],
      })
    ).toThrow(/Invalid option: expected one of/);
  });

  it('rejects a thirteenth comparison run', () => {
    const runIds = Array.from(
      { length: 13 },
      (_, index) => `00000000-0000-4000-8000-${String(index).padStart(12, '0')}`
    );

    expect(() =>
      RunComparisonRequestSchema.parse({ series_representation: 'acquisition-v2', run_ids: runIds })
    ).toThrow(/Too big: expected array to have <=12 items/);
  });

  it('accepts 48 runs by treatment and names the limits when refusing a 49th', () => {
    const runIds = Array.from(
      { length: 49 },
      (_, index) => `00000000-0000-4000-8000-${String(index).padStart(12, '0')}`
    );
    const request = { series_representation: 'acquisition-v2', group_by: 'treatment' };
    expect(
      RunComparisonRequestSchema.safeParse({ ...request, run_ids: runIds.slice(0, 48) }).success
    ).toBe(true);
    expect(() => RunComparisonRequestSchema.parse({ ...request, run_ids: runIds })).toThrow(
      /48 runs and 12 treatments/
    );
  });
});

describe('RunUpdateSchema organism fields', () => {
  it('sends a trimmed strain and keeps null as a clear', () => {
    expect(RunUpdateSchema.parse({ organism_code: 'escherichia_coli', strain: ' K-12 ' })).toEqual({
      organism_code: 'escherichia_coli',
      strain: 'K-12',
    });
    expect(RunUpdateSchema.parse({ organism_code: null, strain: null })).toEqual({
      organism_code: null,
      strain: null,
    });
  });

  it.each([
    { organism_code: 'Escherichia coli' },
    { organism_code: 'x'.repeat(51) },
    { strain: '   ' },
    { strain: 'x'.repeat(201) },
  ])('refuses %j', (body) => {
    expect(RunUpdateSchema.safeParse(body).success).toBe(false);
  });
});
