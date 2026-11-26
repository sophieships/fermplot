import {
  FIXTURE_ACQUISITION_ID,
  fixtureOrigin,
  fixtureDescriptor,
} from '@/lib/validation/__tests__/series-fixtures';
import { describe, expect, it } from 'vitest';
import {
  AssayResultCreateRequestSchema,
  AssayResultReadSchema,
  SampleCreateRequestSchema,
  SampleReadSchema,
  SampleReceiptSchema,
} from '../samples.schema';

const RUN_ID = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const SAMPLE_ID = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';
const METRIC_ID = 'cccccccc-cccc-cccc-cccc-cccccccccccc';
const RESULT_ID = 'dddddddd-dddd-dddd-dddd-dddddddddddd';

const assayResultRead = {
  acquisition_id: FIXTURE_ACQUISITION_ID,
  acquisition_source_segment_id: null,
  observation_origin: fixtureOrigin(),
  descriptor: fixtureDescriptor(RUN_ID, { unit_symbol: 'g/L' }),
  id: RESULT_ID,
  sample_id: SAMPLE_ID,
  run_id: RUN_ID,
  data_source_id: null,
  measurement_type_id: METRIC_ID,
  metric_code: 'glucose',
  metric_display_name: 'Glucose',
  canonical_status: 'canonical_unit_missing',
  measurement_type_version: 1,
  unit_id: null,
  unit_symbol: 'g/L',
  measurement_id: null,
  value_numeric: 4.2,
  value_text: null,
  value_json: null,
  method: 'HPLC',
  preparation: '1:10',
  dilution_factor: 10,
  quality: 'good',
  validation_flags: null,
  metadata: null,
  created_at: '2026-06-01T00:00:00Z',
  updated_at: '2026-06-01T00:00:00Z',
};

const sampleRead = {
  id: SAMPLE_ID,
  run_id: RUN_ID,
  sample_code: 'S-001',
  sample_ts_utc: '2025-02-19T20:00:00Z',
  time_source: 'manual',
  created_at: '2026-06-01T00:00:00Z',
  updated_at: '2026-06-01T00:00:00Z',
};

describe('samples schema round-trip', () => {
  it('parses the receipts the sample and assay commands answer', () => {
    const receipt = {
      receipt_id: RESULT_ID,
      operation: 'assay_result.create',
      idempotency_key: 'key',
      status_code: 201,
      committed_at: '2026-06-01T00:00:00Z',
      result: { kind: 'assay_result', id: RESULT_ID, data_revision: '9' },
    };
    expect(SampleReceiptSchema.parse(receipt).result.data_revision).toBe('9');
    expect(
      SampleReceiptSchema.safeParse({ ...receipt, result: { ...receipt.result, kind: 'run' } })
        .success
    ).toBe(false);
  });

  it('rejects an assay result with an unknown quality value', () => {
    expect(() => AssayResultReadSchema.parse({ ...assayResultRead, quality: 'unknown' })).toThrow();
  });

  it('rejects an assay result stamped without an offset', () => {
    expect(
      AssayResultReadSchema.safeParse({ ...assayResultRead, created_at: '2025-02-19T20:00:00' })
        .success
    ).toBe(false);
  });

  it.each(['created_at', 'sample_ts_utc'])('rejects a sample whose %s has no offset', (field) => {
    expect(SampleReadSchema.safeParse(sampleRead).success).toBe(true);
    expect(
      SampleReadSchema.safeParse({ ...sampleRead, [field]: '2025-02-19T20:00:00' }).success
    ).toBe(false);
  });

  it('accepts value_json as an object or an array', () => {
    const asObject = AssayResultReadSchema.parse({
      ...assayResultRead,
      value_numeric: null,
      value_json: { peaks: 3 },
    });
    expect(asObject.value_json).toEqual({ peaks: 3 });

    const asArray = AssayResultReadSchema.parse({
      ...assayResultRead,
      value_numeric: null,
      value_json: [1, 2, 3],
    });
    expect(asArray.value_json).toEqual([1, 2, 3]);
  });
});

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
