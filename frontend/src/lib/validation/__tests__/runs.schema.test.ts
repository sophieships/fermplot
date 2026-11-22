import { describe, expect, it } from 'vitest';
import { RunComparisonRequestSchema } from '../runs.schema';

const runAId = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';

describe('RunComparisonRequestSchema', () => {
  it('defaults compatibility mode to warn', () => {
    expect(
      RunComparisonRequestSchema.parse({
        series_representation: 'acquisition-v1',
        run_ids: [runAId],
      }).compatibility_mode
    ).toBe('warn');
  });

  it('rejects invalid run ids and unsupported quality values', () => {
    expect(() =>
      RunComparisonRequestSchema.parse({
        series_representation: 'acquisition-v1',
        run_ids: ['run-a'],
      })
    ).toThrow(/Invalid GUID/);

    expect(() =>
      RunComparisonRequestSchema.parse({
        series_representation: 'acquisition-v1',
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
      RunComparisonRequestSchema.parse({ series_representation: 'acquisition-v1', run_ids: runIds })
    ).toThrow(/Too big: expected array to have <=12 items/);
  });
});
