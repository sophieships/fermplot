import { describe, expect, it } from 'vitest';
import metricPresetCodes from '../../../../docs/contracts/fixtures/metric-preset-codes.json';
import {
  DEFAULT_METRIC_PRESET,
  defaultSelection,
  METRIC_PRESETS,
  parseMetricPreset,
  presetForSelection,
  resolvePreset,
} from '../metric-presets';

const REFERENCE_CODES = new Set(metricPresetCodes);

describe('metric presets', () => {
  it('names only metrics the reference defines', () => {
    const unknown = METRIC_PRESETS.flatMap((preset) =>
      preset.members
        .filter((code) => !REFERENCE_CODES.has(code))
        .map((code) => `${preset.id}: ${code}`)
    );

    expect(unknown).toEqual([]);
  });

  it('skips a member the run does not carry rather than plotting nothing', () => {
    expect(resolvePreset('growth', ['od_600', 'product_concentration', 'ph'])).toEqual([
      'product_concentration',
      'od_600',
    ]);
  });

  it('orders panels by the preset, not by the run', () => {
    expect(resolvePreset('process', ['agitation', 'do', 'ph'])).toEqual(['ph', 'do', 'agitation']);
  });
});

describe('defaultSelection', () => {
  it('is the preset when the run carries any of it', () => {
    expect(defaultSelection('growth', ['ph', 'od_600'])).toEqual(['od_600']);
  });

  it('selects the microbial substrates and by-products present in the catalog', () => {
    expect(
      defaultSelection('metabolites', [
        'agitation',
        'lactose_conc',
        'ethanol_conc',
        'acetate_conc',
        'glycerol_conc',
        'methanol_conc',
      ])
    ).toEqual(['methanol_conc', 'glycerol_conc', 'acetate_conc', 'ethanol_conc', 'lactose_conc']);
  });

  it('falls back to the first four metrics for the default preset', () => {
    const selection = defaultSelection('growth', ['ph', 'do', 'temperature', 'agitation', 'cer']);

    expect(selection).toEqual(['ph', 'do', 'temperature', 'agitation']);
  });

  it('selects no metrics for an unavailable non-default preset', () => {
    expect(
      defaultSelection('metabolites', ['ph', 'do', 'temperature', 'agitation', 'cer'])
    ).toEqual([]);
  });
});

describe('presetForSelection', () => {
  const available = ['ph', 'do', 'temperature', 'agitation', 'vessel_weight', 'od_600'];

  it('recognises the preset the chips still match', () => {
    expect(presetForSelection(resolvePreset('process', available), available)).toBe('process');
  });

  it('matches on what the run resolved, not on the written list', () => {
    expect(presetForSelection(['od_600'], available)).toBe('growth');
  });

  it('reads as Custom once a chip is added or removed', () => {
    expect(presetForSelection(['ph', 'do'], available)).toBe('custom');
    expect(presetForSelection([], available)).toBe('custom');
  });
});

describe('parseMetricPreset', () => {
  it('accepts the ids it writes', () => {
    expect(parseMetricPreset('gases')).toBe('gases');
  });

  it('falls back to the default for anything else', () => {
    expect(parseMetricPreset('not-a-preset')).toBe(DEFAULT_METRIC_PRESET);
    expect(parseMetricPreset(null)).toBe(DEFAULT_METRIC_PRESET);
  });
});
