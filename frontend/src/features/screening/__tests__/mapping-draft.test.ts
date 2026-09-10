import { describe, expect, it } from 'vitest';
import { buildMapping, EMPTY_MAPPING_DRAFT, type MappingDraft } from '../lib/mapping-draft';
import { ids } from './fixtures';

const draft = (overrides: Partial<MappingDraft> = {}): MappingDraft => ({
  ...EMPTY_MAPPING_DRAFT,
  mode: 'culture_endpoint:v1',
  plateFormat: '96',
  columns: [{ column: 'OD600', metricId: ids.metric, unitId: '' }],
  ...overrides,
});

describe('buildMapping', () => {
  it('asks for the mode before anything else, so nothing derives it from the file', () => {
    expect(buildMapping({ ...draft(), mode: '' })).toEqual({
      ok: false,
      message: 'Choose which mode this file declares.',
    });
  });

  it('asks for the plate format', () => {
    expect(buildMapping({ ...draft(), plateFormat: '' })).toEqual({
      ok: false,
      message: 'Choose the plate format this file uses.',
    });
  });

  it('asks for at least one mapped metric column', () => {
    expect(buildMapping({ ...draft(), columns: [] })).toEqual({
      ok: false,
      message: 'Map at least one column to a metric.',
    });
  });

  it('sends an unmapped source unit as null, not as an empty string', () => {
    const built = buildMapping(draft());
    expect(built).toEqual({
      ok: true,
      mapping: {
        mode: 'culture_endpoint:v1',
        plate_format: '96',
        timezone: null,
        method: null,
        quality: 'good',
        columns: [{ column: 'OD600', measurement_type_id: ids.metric, unit_id: null }],
      },
    });
  });

  it('refuses a mapping that claims a structural column of its own mode', () => {
    const built = buildMapping(
      draft({ columns: [{ column: 'Sample_Code', metricId: ids.metric, unitId: '' }] })
    );
    expect(built.ok).toBe(false);
    expect(built.ok === false && built.message).toContain('sample_code');
  });

  it('refuses the same column twice, however it is spelled', () => {
    const built = buildMapping(
      draft({
        columns: [
          { column: 'OD600', metricId: ids.metric, unitId: '' },
          { column: 'od600', metricId: ids.metric, unitId: '' },
        ],
      })
    );
    expect(built).toEqual({ ok: false, message: 'Map each column once.' });
  });
});
