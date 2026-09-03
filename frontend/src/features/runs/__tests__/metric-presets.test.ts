import { readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import {
  DEFAULT_METRIC_PRESET,
  MAX_PLOTTED_METRICS,
  METRIC_PRESETS,
  defaultSelection,
  parseMetricPreset,
  presetForSelection,
  resolvePreset,
} from '../lib/metric-presets';

// Read out of the seed (`backend/app/db/seeds/metrics.py`), not copied into a fixture: a
// hand-kept list of codes would go stale silently.
const REFERENCE_CODES: ReadonlySet<string> = new Set(
  [
    ...readFileSync(
      path.resolve(__dirname, '../../../../../backend/app/db/seeds/metrics.py'),
      'utf8'
    ).matchAll(/"code":\s*"([a-z0-9_]+)"/g),
  ].map((match) => match[1])
);

describe('the metrics reference fixture', () => {
  it('is the seed, and it is not empty', () => {
    expect(REFERENCE_CODES.size).toBeGreaterThan(20);
    expect(REFERENCE_CODES.has('ph')).toBe(true);
  });
});

describe('metric presets', () => {
  it('names only metrics the reference defines', () => {
    const unknown = METRIC_PRESETS.flatMap((preset) =>
      preset.members
        .filter((code) => !REFERENCE_CODES.has(code))
        .map((code) => `${preset.id}: ${code}`)
    );

    expect(unknown).toEqual([]);
  });

  it('resolves every preset against a run that carries the whole reference', () => {
    const everything = [...REFERENCE_CODES];

    for (const preset of METRIC_PRESETS) {
      if (preset.id === 'custom') continue;
      const resolved = resolvePreset(preset.id, everything);
      expect(resolved).toEqual(preset.members.slice(0, MAX_PLOTTED_METRICS));
    }
  });

  it('names no metric twice, within a preset or across them', () => {
    const all = METRIC_PRESETS.flatMap((preset) => preset.members);

    expect(all).toHaveLength(new Set(all).size);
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

  it('is written short enough that no preset can overflow the grid', () => {
    for (const preset of METRIC_PRESETS) {
      expect(preset.members.length).toBeLessThanOrEqual(MAX_PLOTTED_METRICS);
    }
  });
});

describe('defaultSelection', () => {
  it('is the preset when the run carries any of it', () => {
    expect(defaultSelection('growth', ['ph', 'od_600'])).toEqual(['od_600']);
  });

  it('falls back to the run’s first metrics rather than an empty grid', () => {
    const selection = defaultSelection('growth', ['ph', 'do', 'temperature', 'agitation', 'cer']);

    expect(selection).toEqual(['ph', 'do', 'temperature', 'agitation']);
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
