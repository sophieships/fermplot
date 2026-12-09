import { describe, expect, it } from 'vitest';
import { makeSample, runPhaseFixture as phase } from '@/__tests__/fixtures/run';
import { metricPanelLogOmissions } from '@/components/charts/metric-panel-option';
import type { RunAssayResult, RunDataResponse, RunDataVariable } from '@/lib/api/endpoints/runs';
import type { AssayResultRead } from '@/lib/api/endpoints/samples';
import { assaySeriesForSnapshot } from '@/lib/assay-overlay';
import { acquisitionTitleSuffixes, seriesColorSlots } from '@/lib/series-identity';
import {
  FIXTURE_ACQUISITION_ID,
  fixtureAssayReadFields,
  fixtureDescriptor,
  fixtureOrigin,
  fixtureRunReadFields,
} from '@/lib/validation/__tests__/series-fixtures';
import {
  buildRunMetricPanels,
  formatHourRange,
  overlayAxisGroup,
  panelFootnote,
  plottableMetrics,
  productionBand,
  runPanelGroups,
  variableChartSeries,
  variableFlaggedPoints,
  variablePoints,
} from '../lib/run-panel-data';

function variable(overrides: Partial<RunDataVariable> = {}): RunDataVariable {
  return {
    acquisition_id: FIXTURE_ACQUISITION_ID,
    descriptor: fixtureDescriptor(undefined, { unit_symbol: null }),
    observation_origins: [0, 6, 12].map((_, index) => fixtureOrigin(index)),
    series_id: 'ph',
    variable_name: 'ph',
    variable_display_name: 'Acidity (pH)',
    unit: null,
    times: [0, 6, 12],
    values: [7.1, 7, 6.9],
    qualities: ['good', 'good', 'good'],
    median_interval_hours: 6,
    gap_after: [false, false, false],
    gap_reasons: [null, null, null],
    terminal_gap_reason: null,
    original_point_count: 3,
    downsampled: false,
    ...overrides,
  };
}

function response(overrides: Partial<RunDataResponse> = {}): RunDataResponse {
  return {
    ...fixtureRunReadFields,
    run_id: 'run-1',
    catalog_fingerprint: 'a'.repeat(64),
    data_revision: '0',
    origin_ts_utc: null,
    origin_kind: null,
    quality_exclusions: [],
    warnings: [],
    downsampled: false,
    samples: [],
    assay_results: [],
    sample_total: 0,
    assay_result_total: 0,
    assay_censored_results: [],
    assay_censored_total: 0,
    events: [],
    phases: [],
    metric_definitions: [],
    unified_time: [0, 6, 12],
    variables: [variable()],
    quality_filter: ['good', 'suspect'],
    ...overrides,
  };
}

describe('variableFlaggedPoints', () => {
  it('pairs each flagged point with its own time, value and quality', () => {
    expect(variableFlaggedPoints(variable({ qualities: ['good', 'suspect', 'bad'] }))).toEqual([
      { hours: 6, value: 7, quality: 'suspect' },
      { hours: 12, value: 6.9, quality: 'bad' },
    ]);
  });

  it('has nothing to mark where a flagged point has no value to plot', () => {
    expect(
      variableFlaggedPoints(
        variable({ values: [7.1, null, 6.9], qualities: ['good', 'suspect', 'good'] })
      )
    ).toEqual([]);
  });
});

describe('panelFootnote', () => {
  it('says what was decimated, and that the extrema survived', () => {
    const footnote = panelFootnote(
      variable({ times: [0, 6], values: [1, 2], downsampled: true, original_point_count: 5214 }),
      0
    );

    expect(footnote).toBe('showing 2 of 5,214 points · extrema preserved');
  });

  it('claims nothing about decimation when the server did none', () => {
    expect(panelFootnote(variable(), 0)).toBe('showing 3 points');
  });

  it('says an offline metric was never a curve', () => {
    expect(panelFootnote(undefined, 14)).toBe('showing 14 assay points · offline, no downsampling');
  });

  it('names a single point in the singular', () => {
    expect(panelFootnote(variable({ times: [6], values: [7], qualities: ['good'] }), 0)).toBe(
      'showing 1 point'
    );
    expect(panelFootnote(undefined, 1)).toBe('showing 1 assay point · offline, no downsampling');
  });
});

describe('variableChartSeries', () => {
  it('keeps stored observations separate from its null break and gap span', () => {
    const series = variableChartSeries(
      variable({
        times: [0, 1, 7],
        values: [1, 2, 3],
        gap_after: [false, true, false],
      })
    );

    expect(series.points).toEqual([
      [0, 1],
      [1, 2],
      [7, null],
      [7, 3],
    ]);
    expect(series.gapSpans).toEqual([{ from: 1, to: 7 }]);
    expect(variablePoints(variable({ times: [0, 1, 7], values: [1, 2, 3] }))).toEqual([
      [0, 1],
      [1, 2],
      [7, 3],
    ]);
  });
});

describe('assaySeriesForSnapshot', () => {
  const sample = makeSample({ id: 's1', sample_time_hours: 6 });
  function result(overrides: Partial<AssayResultRead> = {}): AssayResultRead {
    const descriptor = fixtureDescriptor('run-1', { unit_symbol: 'g/L' });
    descriptor.acquisition.source_kind = 'assay';
    descriptor.acquisition.native_origin = { schema_version: 1, kind: 'sample_collection' };
    return {
      ...fixtureAssayReadFields,
      id: 'result-1',
      sample_id: 's1',
      run_id: 'run-1',
      measurement_type_id: 'measurement-1',
      metric_code: 'od_600',
      metric_display_name: 'OD600',
      value_numeric: 1000,
      unit_symbol: 'mg/L',
      canonical_value_numeric: 1,
      canonical_unit_symbol: 'g/L',
      canonical_status: 'converted',
      quality: 'good',
      acquisition_id: FIXTURE_ACQUISITION_ID,
      acquisition_source_segment_id: null,
      descriptor,
      observation_origin: fixtureOrigin(),
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
      ...overrides,
    };
  }

  it('groups by complete acquisition identity and retains canonical and reported values', () => {
    const first = result();
    const second = result({ id: 'result-2' });
    second.descriptor!.acquisition.id = '123e4567-e89b-42d3-a456-426614174099';
    second.acquisition_id = second.descriptor!.acquisition.id;
    const overlay = assaySeriesForSnapshot([first, second], [sample]);
    expect(overlay.series).toHaveLength(2);
    expect(overlay.series[0].points[0]).toMatchObject({
      hours: 6,
      value: 1,
      reported: { value: 1000, unit: 'mg/L' },
      observationOrigin: fixtureOrigin(),
    });
  });

  it('retains repeated observations from one acquisition', () => {
    const overlay = assaySeriesForSnapshot([result(), result({ id: 'result-2' })], [sample]);
    expect(overlay.series).toHaveLength(1);
    expect(overlay.series[0].points).toHaveLength(2);
  });

  it('counts the observations of an assay-only panel in its footnote', () => {
    const footnotes = (results: RunAssayResult[]) =>
      buildRunMetricPanels(
        response({ variables: [] }),
        ['od_600'],
        assaySeriesForSnapshot(results, [sample]),
        1000
      ).map((panel) => panel.footnote);

    expect(footnotes([result()])).toEqual(['1 independent assay observation · no downsampling']);
    expect(footnotes([result(), result({ id: 'result-2' })])).toEqual([
      '2 independent assay observations · no downsampling',
    ]);
  });

  it('counts unresolved, unconvertible, nonnumeric and untimed observations separately', () => {
    const overlay = assaySeriesForSnapshot(
      [
        result({ descriptor: null }),
        result({ canonical_status: 'unconvertible' }),
        result({ canonical_value_numeric: null }),
        result({ sample_id: 'missing' }),
      ],
      [sample]
    );
    expect(overlay.series).toEqual([]);
    expect(overlay.excluded.map(({ reason }) => reason)).toEqual([
      'identity_unresolved',
      'unconvertible',
      'no_numeric_value',
      'no_sample_time',
    ]);
  });
});

describe('productionBand', () => {
  it('bands production and nothing else', () => {
    expect(productionBand([phase({ phase_type: 'batch' }), phase()], null)).toEqual({
      from: 12,
      to: 48,
    });
  });

  it('converts a wall-clock phase against the run’s own start', () => {
    const start = Date.UTC(2026, 7, 17, 0, 0, 0);
    const band = productionBand(
      [
        phase({
          start_time_hours: null,
          end_time_hours: null,
          start_ts_utc: new Date(start + 12 * 3_600_000).toISOString(),
          end_ts_utc: new Date(start + 48 * 3_600_000).toISOString(),
        }),
      ],
      start
    );

    expect(band).toEqual({ from: 12, to: 48 });
  });

  it('draws no band at a guessed origin', () => {
    expect(
      productionBand(
        [
          phase({
            start_time_hours: null,
            end_time_hours: null,
            start_ts_utc: '2026-08-17T12:00:00Z',
          }),
        ],
        null
      )
    ).toBeNull();
  });

  it('has nothing to draw for a run with no phases', () => {
    expect(productionBand(undefined, null)).toBeNull();
    expect(productionBand([], null)).toBeNull();
  });
});

describe('overlayAxisGroup', () => {
  const ph = variable({ variable_name: 'ph', unit: null });
  const dissolvedOxygen = variable({ variable_name: 'do', unit: '%' });
  const yieldPercent = variable({ variable_name: 'yield', unit: '%' });
  const weight = variable({ variable_name: 'vessel_weight', unit: 'kg' });

  it('takes the first two units, in chip order', () => {
    const group = overlayAxisGroup([ph, dissolvedOxygen, yieldPercent, weight]);

    expect(group.axes.map((axis) => axis.map((v) => v.variable_name))).toEqual([
      ['ph'],
      ['do', 'yield'],
    ]);
  });

  it('names what the one axis group could not take', () => {
    const group = overlayAxisGroup([ph, dissolvedOxygen, weight]);

    expect(group.leftBehind.map((v) => v.variable_name)).toEqual(['vessel_weight']);
  });

  it('leaves nothing behind when there are only two units', () => {
    expect(overlayAxisGroup([ph, dissolvedOxygen]).leftBehind).toEqual([]);
  });
});

describe('plottableMetrics', () => {
  it('takes the category from the reference, and Other when it is unknown', () => {
    const metrics = plottableMetrics(
      [variable(), variable({ variable_name: 'made_up' })],
      [{ code: 'ph', measurement_category: 'process_variable' }]
    );

    expect(metrics[0].category).toBe('process_variable');
    expect(metrics[1].category).toBeNull();
  });
});

describe('variablePoints and formatHourRange', () => {
  it('pairs each time with its value, gaps included', () => {
    expect(variablePoints(variable({ times: [0, 6], values: [1, null] }))).toEqual([
      [0, 1],
      [6, null],
    ]);
  });

  it('states a span the way the grid footnote does', () => {
    expect(formatHourRange([0, 311.6])).toBe('0–312 h');
  });
});

describe('acquisition panels', () => {
  it('keeps two same-metric probes separate and keeps their source-relative origins independent', () => {
    const probe = (seriesId: string, index: number) => {
      const descriptor = fixtureDescriptor('run-1');
      descriptor.acquisition.id = `123e4567-e89b-42d3-a456-42661417400${index}`;
      descriptor.acquisition.channel_label = `Probe ${index + 1}`;
      descriptor.acquisition.native_origin = {
        schema_version: 1,
        kind: 'source_relative',
        data_source_id: descriptor.acquisition.id,
      };
      descriptor.view.run_origin_ts_utc = null;
      descriptor.view.run_origin_kind = null;
      const acquisitionId = descriptor.acquisition.id;
      return variable({ series_id: seriesId, descriptor, acquisition_id: acquisitionId });
    };
    const first = probe('probe-a', 0);
    const second = probe('probe-b', 1);
    const panels = buildRunMetricPanels(
      response({ variables: [first, second] }),
      ['ph'],
      { series: [], excluded: [] },
      2000
    );
    expect(panels.map((panel) => panel.code)).toEqual(['probe-a', 'probe-b']);
    expect(panels.map((panel) => panel.name)).toEqual([
      'Acidity (pH) · Probe 1',
      'Acidity (pH) · Probe 2',
    ]);
    expect(
      buildRunMetricPanels(
        response({ variables: [first] }),
        ['ph'],
        { series: [], excluded: [] },
        2000
      )[0].name
    ).toBe('Acidity (pH)');
    expect(panels.map((panel) => panel.chartPoints)).toEqual([
      first.times.map((hour, index) => [hour, first.values[index]]),
      second.times.map((hour, index) => [hour, second.values[index]]),
    ]);
    expect(runPanelGroups(panels).map((group) => group.label)).toEqual([
      'Source-relative hours (uploaded file)',
      'Source-relative hours (uploaded file)',
    ]);
    second.descriptor.view.run_origin_ts_utc = '2026-01-01T00:00:00Z';
    first.descriptor.view.run_origin_ts_utc = '2026-01-01T00:00:00Z';
    expect(runPanelGroups(panels)).toHaveLength(1);
  });

  it('tells unlabelled acquisitions apart without the id: by source kind, then by order', () => {
    const acquisition = (index: number, sourceKind: 'timeseries' | 'assay' = 'timeseries') => ({
      ...fixtureDescriptor('run-1').acquisition,
      id: `123e4567-e89b-42d3-a456-42661417400${index}`,
      source_kind: sourceKind,
    });
    expect(acquisitionTitleSuffixes([acquisition(0), acquisition(1)])).toEqual([
      'acquisition 1',
      'acquisition 2',
    ]);
    expect(acquisitionTitleSuffixes([acquisition(0), acquisition(1, 'assay')])).toEqual([
      'online',
      'assay',
    ]);
    expect(
      acquisitionTitleSuffixes([
        { ...acquisition(0), channel_label: 'Probe A' },
        acquisition(1),
        acquisition(2),
      ])
    ).toEqual(['Probe A', 'acquisition 1', 'acquisition 2']);

    const probe = variable({ series_id: 'probe' });
    probe.descriptor = fixtureDescriptor('run-1', { acquisition: acquisition(0) });
    const offline = variable({ series_id: 'offline' });
    offline.descriptor = fixtureDescriptor('run-1', { acquisition: acquisition(1, 'assay') });
    const panels = buildRunMetricPanels(
      response({ variables: [probe, offline] }),
      ['ph'],
      { series: [], excluded: [] },
      2000
    );
    expect(panels.map((panel) => panel.name)).toEqual([
      'Acidity (pH) · online',
      'Acidity (pH) · assay',
    ]);
  });
});

describe('manual assay entries (#1265)', () => {
  const ENTRY_IDS = [
    '223e4567-e89b-42d3-a456-426614174001',
    '223e4567-e89b-42d3-a456-426614174002',
    '223e4567-e89b-42d3-a456-426614174003',
  ];
  const samples = [
    makeSample({ id: 's24', sample_code: 'S-24', sample_time_hours: 24 }),
    makeSample({
      id: 's12',
      sample_code: 'S-12',
      sample_name: 'Feed check',
      sample_time_hours: 12,
    }),
    makeSample({ id: 's36', sample_code: 'S-36', sample_time_hours: 36 }),
  ];

  function manualEntry(
    index: number,
    sampleId: string,
    value: number,
    method: string | null = null
  ): AssayResultRead {
    const descriptor = fixtureDescriptor('run-1', { unit_symbol: 'g/L', method });
    descriptor.acquisition.id = `323e4567-e89b-42d3-a456-4266141740${index}0`;
    descriptor.acquisition.source_kind = 'assay';
    descriptor.acquisition.native_origin = {
      schema_version: 1,
      kind: 'manual_entry',
      entry_id: ENTRY_IDS[index],
    };
    return {
      ...fixtureAssayReadFields,
      id: ENTRY_IDS[index],
      sample_id: sampleId,
      run_id: 'run-1',
      measurement_type_id: 'measurement-1',
      metric_code: 'glucose',
      metric_display_name: 'Glucose concentration',
      value_numeric: value,
      unit_symbol: 'g/L',
      canonical_value_numeric: value,
      canonical_unit_symbol: 'g/L',
      canonical_status: 'converted',
      quality: 'good',
      acquisition_id: descriptor.acquisition.id,
      acquisition_source_segment_id: null,
      descriptor,
      observation_origin: { kind: 'manual_entry', entry_id: ENTRY_IDS[index] },
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    };
  }

  // Entered in the order the issue saw: the 24 h entry first, so it was "assay 1". Each
  // entry records its own method, one of them none.
  const entries = () => [
    manualEntry(0, 's24', 0.12, 'YSI 2950'),
    manualEntry(1, 's12', 0.05, 'HPLC'),
    manualEntry(2, 's36', 0.08),
  ];

  function onlineGlucose(): RunDataVariable {
    const online = variable({ series_id: 'glucose-online', variable_name: 'glucose' });
    online.variable_display_name = 'Glucose';
    online.descriptor = fixtureDescriptor('run-1', { unit_symbol: 'g/L' });
    online.unit = 'g/L';
    return online;
  }

  it("draws one analyte's entries on one panel, each point keeping its entry and sample", () => {
    const panels = buildRunMetricPanels(
      response({ variables: [onlineGlucose()] }),
      ['glucose'],
      assaySeriesForSnapshot(entries(), samples),
      2000
    );

    expect(panels.map((panel) => panel.name)).toEqual([
      'Glucose · online',
      'Glucose concentration · manual',
    ]);
    const manual = panels[1];
    expect(
      manual.assayPoints.map((point) => [point.hours, point.value, point.observation])
    ).toEqual([
      [12, 0.05, 'Feed check · HPLC'],
      [24, 0.12, 'S-24 · YSI 2950'],
      [36, 0.08, 'S-36'],
    ]);
    expect(manual.observationOrigins).toEqual([
      { kind: 'manual_entry', entry_id: '223e4567-e89b-42d3-a456-426614174002' },
      { kind: 'manual_entry', entry_id: '223e4567-e89b-42d3-a456-426614174001' },
      { kind: 'manual_entry', entry_id: '223e4567-e89b-42d3-a456-426614174003' },
    ]);
    expect(manual.descriptors.map((descriptor) => descriptor.acquisition.id)).toEqual([
      '323e4567-e89b-42d3-a456-426614174000',
      '323e4567-e89b-42d3-a456-426614174010',
      '323e4567-e89b-42d3-a456-426614174020',
    ]);
    expect(runPanelGroups(panels)).toHaveLength(1);
  });

  it('keeps entries apart when no run origin puts them on one time axis', () => {
    const unplaced = entries();
    for (const entry of unplaced) {
      entry.descriptor!.view.run_origin_ts_utc = null;
      entry.descriptor!.view.run_origin_kind = null;
    }

    expect(assaySeriesForSnapshot(unplaced, samples).series).toHaveLength(3);
  });

  it('keeps an imported assay acquisition apart from the manual entries', () => {
    const imported = manualEntry(0, 's24', 0.2);
    imported.id = 'imported-1';
    imported.descriptor!.acquisition.native_origin = {
      schema_version: 1,
      kind: 'sample_collection',
    };
    imported.observation_origin = fixtureOrigin();

    const series = assaySeriesForSnapshot([...entries(), imported], samples).series;

    expect(series.map((entry) => entry.points.length)).toEqual([3, 1]);
  });
});

describe('seriesColorSlots (#1266)', () => {
  it('colours each plotted series by plot position, and a metric by its first series', () => {
    const slots = seriesColorSlots([
      { key: 'glucose-online', metricCode: 'glucose' },
      { key: 'assay:glucose-manual', metricCode: 'glucose' },
      { key: 'lactate-online', metricCode: 'lactate' },
    ]);

    expect([...slots.series]).toEqual([
      ['glucose-online', 0],
      ['assay:glucose-manual', 1],
      ['lactate-online', 2],
    ]);
    expect([...slots.metric]).toEqual([
      ['glucose', 0],
      ['lactate', 2],
    ]);
  });
});

describe('run panel log omissions', () => {
  it('counts flagged readings once without collapsing repeated measurements', () => {
    const data = response({
      variables: [
        variable({
          times: [0, 6, 6, 12],
          values: [1, 0, 0, null],
          qualities: ['suspect', 'suspect', 'bad', 'good'],
          gap_after: [true, false, false, false],
        }),
      ],
    });
    const [panel] = buildRunMetricPanels(data, ['ph'], { series: [], excluded: [] }, 1000);

    expect(
      metricPanelLogOmissions({
        metricName: panel.name,
        points: panel.chartPoints,
        assayPoints: panel.assayPoints,
        flaggedPoints: panel.flaggedPoints,
      })
    ).toEqual({ omitted: 2, drawn: 1 });
    expect(panel.flaggedPoints).toHaveLength(3);
    expect(panel.chartPoints).toEqual([
      [0, 1],
      [6, null],
      [6, 0],
      [6, 0],
      [12, null],
    ]);
    expect(data.variables[0].values).toEqual([1, 0, 0, null]);
  });
});
