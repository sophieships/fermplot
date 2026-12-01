import { describe, expect, it } from 'vitest';
import { AssayResultCreateRequestSchema, SampleCreateRequestSchema } from '../samples.schema';

const METRIC_ID = 'cccccccc-cccc-cccc-cccc-cccccccccccc';

describe('SampleCreateRequestSchema', () => {
  it('applies manual defaults and accepts a time anchor', () => {
    const parsed = SampleCreateRequestSchema.parse({
      sample_code: 'S-002',
      sample_time_hours: 12,
    });
    expect(parsed.time_source).toBe('manual');
    expect(parsed.source_type).toBe('manual');
  });

  it('requires a time anchor', () => {
    expect(() => SampleCreateRequestSchema.parse({ sample_code: 'S-003' })).toThrow(
      /sample_time_hours or sample_ts_utc/
    );
  });
});

describe('AssayResultCreateRequestSchema', () => {
  it('accepts a single numeric value with a unit symbol', () => {
    const parsed = AssayResultCreateRequestSchema.parse({
      measurement_type_code: 'glucose',
      unit_symbol: 'g/L',
      value_numeric: 4.2,
    });
    expect(parsed.quality).toBe('good');
    expect(parsed.value_numeric).toBe(4.2);
  });

  it('accepts a unit_id-only selector', () => {
    const parsed = AssayResultCreateRequestSchema.parse({
      measurement_type_code: 'glucose',
      unit_id: METRIC_ID,
      value_numeric: 4.2,
    });
    expect(parsed.unit_id).toBe(METRIC_ID);
    expect(parsed.unit_symbol).toBeUndefined();
  });

  it.each([
    ['no value field', { unit_symbol: 'g/L' }, /Exactly one value field/],
    [
      'two value fields',
      { unit_symbol: 'g/L', value_numeric: 4.2, value_text: 'high' },
      /Exactly one value field/,
    ],
    ['neither unit selector', { value_numeric: 4.2 }, /exactly one of unit_id or unit_symbol/],
    [
      'both unit_id and unit_symbol',
      { unit_id: METRIC_ID, unit_symbol: 'g/L', value_numeric: 4.2 },
      /exactly one of unit_id or unit_symbol/,
    ],
    [
      'a non-positive dilution factor',
      { unit_symbol: 'g/L', value_numeric: 4.2, dilution_factor: 0 },
      /./,
    ],
  ])('rejects providing %s', (_name, body, message) => {
    expect(() =>
      AssayResultCreateRequestSchema.parse({ measurement_type_code: 'glucose', ...body })
    ).toThrow(message);
  });
});
