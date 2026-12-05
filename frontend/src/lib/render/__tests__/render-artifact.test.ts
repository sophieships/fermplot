import { describe, expect, it } from 'vitest';
import { artifactFixture } from '@/__tests__/artifact-fixtures';
import { UNSTYLED_CHART_THEME } from '@/lib/chart-theme';
import {
  ArtifactPayloadSchema,
  KpiPayloadSchema,
  PAYLOAD_SCHEMA_BUILD,
  RENDERER_PROFILE,
  ResponseTablePayloadSchema,
  SeriesPayloadSchema,
} from '@/lib/validation/artifacts.schema';
import { artifactChartOption } from '../artifact-chart-option';
import type { RenderOptions } from '../artifact-rendering';
import { renderArtifact, renderStoredPayload } from '../render-artifact';

const options: RenderOptions = {
  width: 1024,
  height: 320,
  theme: UNSTYLED_CHART_THEME,
  locale: 'en-US',
  timeZone: 'UTC',
  profile: RENDERER_PROFILE,
};

function seriesRendering() {
  const payload = SeriesPayloadSchema.parse(artifactFixture('timeseries-v1'));
  return { payload, rendering: renderArtifact(payload, 'Titer', options) };
}

describe('timeseries rendering', () => {
  it('plots the stored values and repeats them in the retained-point table', () => {
    const { payload, rendering } = seriesRendering();
    expect(rendering.charts).toHaveLength(1);
    const chart = rendering.charts[0];
    expect(chart.series.map((series) => series.runId)).toEqual(
      payload.series.map((series) => series.run_id)
    );
    expect(chart.series[0].points).toEqual([
      [0, 1],
      [1, 3],
      [2, 5],
    ]);
    expect(chart.series[1].points).toEqual([
      [0, 2],
      [1, 6],
      [2, 10],
    ]);

    const table = rendering.tables[0];
    const stored = payload.series.flatMap((series) =>
      series.times.map((time, index) => [time, series.values[index]])
    );
    const tabled = table.rows.map((row) => [row.cells[1].value, row.cells[3].value]);
    expect(tabled).toEqual(stored);
  });

  it('labels every curve with the run name frozen at capture', () => {
    const { rendering } = seriesRendering();
    expect(rendering.charts[0].series.map((series) => series.name)).toEqual([
      'Artifact run 0',
      'Artifact run 1',
    ]);
    const run = rendering.tables[0].rows[0].cells[0];
    expect(run.text).toBe('Artifact run 0');
    expect(run.detail).toBeNull();
  });

  it('keeps two runs apart when they were captured under one label', () => {
    const document = artifactFixture('timeseries-v1') as { series: { run_label: string }[] };
    document.series[1].run_label = document.series[0].run_label;
    const payload = SeriesPayloadSchema.parse(document);
    const rendering = renderArtifact(payload, 'Titer', options);
    expect(rendering.charts[0].series.map((series) => series.name)).toEqual([
      'Artifact run 0 (1)',
      'Artifact run 0 (2)',
    ]);
  });

  it('names no run, series or source identity anywhere in the table', () => {
    const { payload, rendering } = seriesRendering();
    const identities = [
      payload.series[0].run_id,
      payload.series[0].series_id,
      ...payload.series[0].observation_origins.map((origin) =>
        origin.kind === 'source_cell' ? origin.data_source_id : ''
      ),
    ].filter(Boolean);
    const printed = rendering.tables[0].rows
      .flatMap((row) => row.cells.flatMap((cell) => [cell.text, cell.detail ?? '']))
      .join(' ');
    for (const identity of identities) expect(printed).not.toContain(identity);
    expect(printed).not.toMatch(/[0-9a-f]{32}/);
  });

  it('heads the chart and its value column with the unit exactly once', () => {
    const document = artifactFixture('timeseries-v1') as {
      series: { variable_display_name: string }[];
    };
    for (const series of document.series) series.variable_display_name = 'Agitation (RPM)';
    const rendering = renderArtifact(
      SeriesPayloadSchema.parse({
        ...document,
        series: document.series.map((series) => ({ ...series, unit: 'RPM' })),
      }),
      'Agitation',
      options
    );
    expect(rendering.charts[0].metricLabel).toBe('Agitation (RPM)');
    const table = rendering.tables[0];
    expect(table.columns[3]).toMatchObject({ label: 'Agitation (RPM)', unit: null });
    expect(table.caption).toBe('Data points: Agitation (RPM)');
  });

  it('says what the x axis measures instead of naming the stored frame', () => {
    const { rendering } = seriesRendering();
    expect(rendering.charts[0].xAxisLabel).toBe('Elapsed hours');

    const document = artifactFixture('timeseries-v1') as {
      series: { frame: string; anchor_event_type: string | null }[];
    };
    for (const series of document.series) {
      series.frame = 'anchor_relative';
      series.anchor_event_type = 'inoculation';
    }
    const anchored = renderArtifact(SeriesPayloadSchema.parse(document), 'Titer', options);
    expect(anchored.charts[0].xAxisLabel).toBe('Hours from inoculation');
    expect(artifactChartOption(anchored.charts[0], options).xAxis).toMatchObject({
      name: 'Hours from inoculation',
    });
  });

  it('prints one timestamp per row and elapsed hours to two decimals', () => {
    const { rendering } = seriesRendering();
    const row = rendering.tables[0].rows[1];
    expect(row.cells[1].text).toBe('1.00');
    expect(row.cells[2].text).toBe('1 Jan 2026, 01:00:00 UTC');
    expect(row.cells[2].detail).toBeNull();
  });

  it('leaves out a column whose every row carries the same default', () => {
    const { rendering } = seriesRendering();
    const keys = rendering.tables[0].columns.map((column) => column.key);
    expect(keys).toEqual(['run', 'time', 'timestamp', 'value', 'origin']);
  });

  it('carries the exact number beside its presentation, never only the text', () => {
    const { rendering } = seriesRendering();
    const cell = rendering.tables[0].rows[2].cells[3];
    expect(cell.value).toBe(5);
    expect(cell.text).toBe('5');
    const recovered = rendering.tables[0].rows.reduce(
      (total, row) => total + (row.cells[3].value ?? 0),
      0
    );
    expect(recovered).toBe(27);
  });

  it('gives the chart series the same numbers the option hands ECharts', () => {
    const { rendering } = seriesRendering();
    const option = artifactChartOption(rendering.charts[0], options);
    const lines = (option.series as { type: string; data: [number, number][] }[]).filter(
      (series) => series.type === 'line' && series.data.length > 0
    );
    expect(lines.map((series) => series.data)).toEqual([
      [
        [0, 1],
        [1, 3],
        [2, 5],
      ],
      [
        [0, 2],
        [1, 6],
        [2, 10],
      ],
    ]);
  });

  it('states the frame, unit, quality filter and counts', () => {
    const { rendering } = seriesRendering();
    const facts = Object.fromEntries(rendering.facts.map((fact) => [fact.label, fact.value]));
    expect(facts.Frame).toBe('Elapsed hours from each run’s own start');
    expect(facts.Units).toBe('g/L-artifact');
    expect(facts['Quality filter']).toBe('good, suspect');
    expect(facts.Points).toBe('6 retained of 6, 0 excluded');
  });

  it('names the source runs as they were labeled at capture', () => {
    const { rendering } = seriesRendering();
    const facts = Object.fromEntries(rendering.facts.map((fact) => [fact.label, fact.value]));
    expect(facts['Source runs']).toBe('Artifact run 0, Artifact run 1');
  });

  it('counts a source run that left no series on the chart', () => {
    const document = artifactFixture('timeseries-v1') as {
      input_revisions: { run_id: string; data_revision: string }[];
    };
    const payload = SeriesPayloadSchema.parse({
      ...document,
      input_revisions: [
        ...document.input_revisions,
        { run_id: '0b6f3a52-2f53-4c43-9b55-0f0d1c3a7e11', data_revision: '0' },
      ],
    });
    const facts = Object.fromEntries(
      renderArtifact(payload, 'Titer', options).facts.map((fact) => [fact.label, fact.value])
    );
    expect(facts['Source runs']).toBe('Artifact run 0, Artifact run 1, 1 more without a series');
  });

  it('flags a gap and a non-good quality with a label, not only a colour', () => {
    const payload = SeriesPayloadSchema.parse(artifactFixture('timeseries-v1'));
    const gapped = {
      ...payload,
      series: [
        {
          ...payload.series[0],
          qualities: ['good', 'suspect', 'good'] as const,
          gap_after: [true, false, false],
        },
        payload.series[1],
      ],
    };
    const rendering = renderArtifact(
      SeriesPayloadSchema.parse(JSON.parse(JSON.stringify(gapped))),
      'Titer',
      options
    );
    const chart = rendering.charts[0];
    expect(chart.series[0].gapSpans).toEqual([{ from: 0, to: 1 }]);
    expect(chart.series[0].points).toEqual([
      [0, 1],
      [1, null],
      [1, 3],
      [2, 5],
    ]);
    expect(chart.series[0].flaggedPoints).toEqual([{ hours: 1, value: 3, quality: 'suspect' }]);
    const table = rendering.tables[0];
    expect(table.columns.map((column) => column.key)).toContain('quality');
    expect(table.rows[1].cells[4].status?.label).toBe('Suspect');
    expect(table.rows[1].cells[4].status?.glyph).toBe('!');
    expect(table.rows[0].cells[4].status).toBeNull();
    expect(table.rows[0].cells[5].status?.label).toBe('Gap');
  });

  it('reports an empty capture rather than drawing nothing', () => {
    const payload = SeriesPayloadSchema.parse(artifactFixture('timeseries-v1'));
    const empty = SeriesPayloadSchema.parse({
      ...JSON.parse(JSON.stringify(payload)),
      series: [],
      retained_point_count: 0,
      original_point_count: 0,
      excluded_point_count: 0,
      discovered_series: 0,
    });
    const rendering = renderArtifact(empty, 'Titer', options);
    expect(rendering.charts).toHaveLength(0);
    expect(rendering.notices.map((notice) => notice.code)).toContain('no_series');
    expect(rendering.notices[0].status.tone).toBe('blocked');
    expect(rendering.notices[0].status.label).toBe('Empty');
  });

  it('names every missing series and why it is absent', () => {
    const payload = SeriesPayloadSchema.parse(artifactFixture('timeseries-v1'));
    const withMissing = SeriesPayloadSchema.parse({
      ...JSON.parse(JSON.stringify(payload)),
      missing_series: [
        {
          run_id: payload.series[0].run_id,
          variable_name: 'ph',
          descriptor: null,
          reason: 'missing_anchor',
        },
      ],
    });
    const rendering = renderArtifact(withMissing, 'Titer', options);
    const notice = rendering.notices.find((entry) => entry.code.startsWith('missing_series:'));
    expect(notice?.message).toContain('ph is absent for run');
    expect(notice?.message).toContain('no anchor event for this alignment');
  });
});

describe('process phases', () => {
  function withPhases(phases: unknown) {
    const document = artifactFixture('timeseries-v1') as Record<string, unknown>;
    return SeriesPayloadSchema.parse({ ...document, phases });
  }

  it('draws a band per phase type and names it', () => {
    const runId = SeriesPayloadSchema.parse(artifactFixture('timeseries-v1')).series[0].run_id;
    const payload = withPhases({
      [runId]: [
        {
          id: 'phase-1',
          run_id: runId,
          phase_type: 'production',
          start_ts_utc: '2026-01-01T00:30:00Z',
          end_ts_utc: '2026-01-01T01:30:00Z',
        },
      ],
    });
    const rendering = renderArtifact(payload, 'Titer', options);
    expect(rendering.charts[0].phaseBands).toEqual([{ label: 'Production', from: 0.5, to: 1.5 }]);

    const option = artifactChartOption(rendering.charts[0], options);
    const annotation = (option.series as { markArea?: { data: { xAxis: number }[][] } }[]).find(
      (series) => series.markArea !== undefined
    );
    expect(annotation?.markArea?.data).toContainEqual([
      { xAxis: 0.5, itemStyle: expect.anything() },
      { xAxis: 1.5 },
    ]);
    const facts = Object.fromEntries(rendering.facts.map((fact) => [fact.label, fact.value]));
    expect(facts['Process phases']).toBe('Production');
  });

  it('says so when the capture carries no phases', () => {
    const rendering = renderArtifact(
      SeriesPayloadSchema.parse(artifactFixture('timeseries-v1')),
      'Titer',
      options
    );
    expect(rendering.charts[0].phaseBands).toEqual([]);
    const facts = Object.fromEntries(rendering.facts.map((fact) => [fact.label, fact.value]));
    expect(facts['Process phases']).toBe('not captured');
  });
});

describe('response table rendering', () => {
  it('lays the retained scalars out with their exact values and freshness', () => {
    const payload = ResponseTablePayloadSchema.parse(artifactFixture('response-table-v1'));
    const rendering = renderArtifact(payload, 'Matrix', options);
    const table = rendering.tables[0];
    expect(table.columns.map((column) => column.label)).toEqual(['Run', 'Mean']);
    expect(table.rows.map((row) => row.cells[1].value)).toEqual([3, 6]);
    expect(table.rows[0].cells[1].text).toBe('3 g/L-artifact');
    expect(table.rows[0].cells[1].status?.label).toBe('Current');
    expect(table.rows[0].cells[0].detail).toContain('Control');
  });

  it('reports coverage and the resolved cohort', () => {
    const payload = ResponseTablePayloadSchema.parse(artifactFixture('response-table-v1'));
    const rendering = renderArtifact(payload, 'Matrix', options);
    const facts = Object.fromEntries(rendering.facts.map((fact) => [fact.label, fact.value]));
    expect(facts.Coverage).toBe('2 of 2 cells carry a value');
    expect(facts.Cohort).toBe(
      '2 experiment runs, 0 references, 0 planned units without an execution'
    );
    expect(facts['Approved plan']).toBe('registered');
    expect(facts['Response specifications']).toBe('Mean v1');
    expect(rendering.notices).toHaveLength(0);
  });

  it('renders the saved filter coverage and each excluded run using its retained reason', () => {
    const payload = ResponseTablePayloadSchema.parse(artifactFixture('response-table-v1'));
    const matrix = payload.matrix;
    const stored = ResponseTablePayloadSchema.parse({
      ...payload,
      matrix: {
        ...matrix,
        rows: [],
        resolved_run_ids: [],
        filtered_runs: 0,
        filter_coverage: {
          evaluated_runs: 0,
          not_evaluable_runs: 2,
          exclusions: [
            {
              run_id: matrix.rows[0].id,
              run_name: 'B21',
              reason: {
                kind: 'response',
                freshness: 'stale',
                freshness_reasons: ['spec_changed'],
                unavailable_reason: null,
                outcome_reason: null,
                failure_code: null,
              },
            },
            {
              run_id: matrix.rows[1].id,
              run_name: 'B22',
              reason: {
                kind: 'response',
                freshness: 'current',
                freshness_reasons: [],
                unavailable_reason: null,
                outcome_reason: 'phase_binding_missing',
                failure_code: null,
              },
            },
          ],
        },
      },
    });
    const rendering = renderArtifact(stored, 'Matrix', options);
    const facts = Object.fromEntries(rendering.facts.map((fact) => [fact.label, fact.value]));
    expect(facts['Table filter']).toBe('0 matched · 0 evaluated · 2 not evaluable');
    expect(rendering.notices[0].message).toBe('No runs could be evaluated for this table filter.');
    const exclusions = rendering.tables.find((table) => table.caption === 'Runs not evaluable');
    expect(exclusions?.rows.map((row) => row.cells.map((cell) => cell.text))).toEqual([
      ['B21', 'Stale: the definition changed'],
      ['B22', 'this run has no bound phase'],
    ]);
  });

  it('marks a cell with no published computation as missing', () => {
    const document = artifactFixture('response-table-v1') as {
      matrix: { rows: { cells: { scalar: unknown; freshness: string }[] }[] };
    };
    document.matrix.rows[1].cells[0].scalar = null;
    document.matrix.rows[1].cells[0].freshness = 'uncomputed';
    const rendering = renderArtifact(ResponseTablePayloadSchema.parse(document), 'Matrix', options);
    const cell = rendering.tables[0].rows[1].cells[1];
    expect(cell.value).toBeNull();
    expect(cell.status?.label).toBe('Not computed');
    expect(rendering.notices.map((notice) => notice.code)).toContain('missing_cells');
  });
});

describe('kpi rendering', () => {
  it('reports the stored statistic and pins every contributor', () => {
    const payload = KpiPayloadSchema.parse(artifactFixture('kpi-v1'));
    const rendering = renderArtifact(payload, 'Mean titer', options);
    expect(rendering.kpi?.value).toBe(4.5);
    expect(rendering.kpi?.text).toBe('4.5 g/L-artifact');
    expect(rendering.kpi?.statistic).toBe('Mean');
    expect(rendering.kpi?.scope).toBe('Mean - all blocks - all roles');
    expect(rendering.tables[0].rows.map((row) => row.cells[0].text)).toEqual([
      'Artifact run 0',
      'Artifact run 1',
    ]);
    expect(rendering.tables[0].rows.map((row) => row.cells[1].value)).toEqual([3, 6]);
    expect(rendering.tables[0].rows.map((row) => row.cells[0].detail)).toEqual([
      'Control - No block declared',
      'Treatment - No block declared',
    ]);
    const facts = Object.fromEntries(rendering.facts.map((fact) => [fact.label, fact.value]));
    expect(facts.Denominators).toBe('2 eligible of 2 candidates');
  });

  it('renders a historical KPI with named runs in the unblocked scope', () => {
    const result = renderStoredPayload(
      artifactFixture('kpi-v1-before-all-blocks'),
      'Mean titer',
      options,
      PAYLOAD_SCHEMA_BUILD
    );
    expect(result.supported).toBe(true);
    if (!result.supported) throw new Error('unreachable');
    expect(result.rendering.kpi?.text).toBe('4.5 g/L-artifact');
    expect(result.rendering.kpi?.scope).toBe('Mean - unblocked runs - all roles');
    expect(result.rendering.tables[0].rows.map((row) => row.cells[0].text)).toEqual([
      'Artifact run 0',
      'Artifact run 1',
    ]);
  });

  it('uses the run ID for a maximum frozen before contributors carried their label', () => {
    const document = artifactFixture('kpi-v1-before-run-labels') as Record<string, unknown>;
    const result = renderStoredPayload(
      { ...document, statistic: 'maximum', value: 6 },
      'Maximum titer',
      options,
      PAYLOAD_SCHEMA_BUILD
    );
    expect(result.supported).toBe(true);
    if (!result.supported) throw new Error('unreachable');
    expect(result.rendering.kpi?.text).toBe('6 g/L-artifact');
    expect(result.rendering.kpi?.scope).toBe('Mean - unblocked runs - all roles');
    expect(result.rendering.kpi?.runLabels).toEqual(['3f54e5fe-b557-4c42-8ee3-fd0e52d5ba77']);
    expect(result.rendering.tables[0].rows.map((row) => row.cells[0].text)).toEqual([
      '64810e7e-e135-4bac-88bb-76d9e68a1663',
      '3f54e5fe-b557-4c42-8ee3-fd0e52d5ba77',
    ]);
    expect(result.rendering.tables[0].rows.map((row) => row.cells[0].detail)).toEqual([null, null]);
  });

  it('names every tied minimum and excludes a different scalar that displays the same value', () => {
    const payload = KpiPayloadSchema.parse(artifactFixture('kpi-v1'));
    const [first, second] = payload.contributors;
    const rendering = renderArtifact(
      {
        ...payload,
        statistic: 'minimum',
        value: 3,
        candidate_count: 3,
        eligible_count: 3,
        contributors: [
          first,
          { ...second, value: 3 },
          {
            ...second,
            run_id: 'c0de5de2-8819-4ee5-856b-a179df9c98b8',
            analysis_result_id: '9ebc0490-3331-4c67-a1cf-618ea67a51e0',
            run_label: 'Near the minimum',
            value: 3.0001,
          },
        ],
      },
      'Minimum titer',
      options
    );

    expect(rendering.kpi?.runLabels).toEqual(['Artifact run 0', 'Artifact run 1']);
  });

  it('blocks a KPI with no eligible result instead of showing a bare dash', () => {
    const document = artifactFixture('kpi-v1') as Record<string, unknown>;
    const empty = KpiPayloadSchema.parse({
      ...document,
      value: null,
      eligible_count: 0,
      contributors: [],
    });
    const rendering = renderArtifact(empty, 'Mean titer', options);
    expect(rendering.kpi?.status.tone).toBe('blocked');
    expect(rendering.kpi?.status.label).toBe('No eligible result');
    expect(rendering.notices.map((notice) => notice.code)).toContain('no_eligible_result');
  });

  it('drops the unit from a counting statistic', () => {
    const document = artifactFixture('kpi-v1') as Record<string, unknown>;
    const counted = KpiPayloadSchema.parse({ ...document, statistic: 'eligible_count', value: 2 });
    const rendering = renderArtifact(counted, 'Eligible runs', options);
    expect(rendering.kpi?.text).toBe('2');
    expect(rendering.kpi?.unitSymbol).toBeNull();
  });
});

describe('missing series', () => {
  it('names every reason a discovered series is absent in words', () => {
    const payload = SeriesPayloadSchema.parse(artifactFixture('timeseries-missing-series'));
    const rendering = renderArtifact(payload, 'Titer', options);
    const messages = rendering.notices
      .filter((notice) => notice.code.startsWith('missing_series:'))
      .map((notice) => notice.message);
    expect(messages).toEqual([
      'synthetic_artifact_purity is absent for run 64810e7e-e135-4bac-88bb-76d9e68a1663: its observations are not eligible for a scientific read.',
      'synthetic_artifact_purity is absent for run 3f54e5fe-b557-4c42-8ee3-fd0e52d5ba77: no numeric observation passed the selection.',
    ]);
  });
});

describe('narrative rendering', () => {
  it('keeps the sanitized blocks and their frozen citations', () => {
    const payload = ArtifactPayloadSchema.parse(artifactFixture('markdown-v1'));
    const rendering = renderArtifact(payload, 'Findings', options);
    expect(rendering.narrative?.blocks).toHaveLength(2);
    expect(rendering.narrative?.citations[0].payload_hash).toMatch(/^[0-9a-f]{64}$/);
    expect(rendering.notices).toHaveLength(0);
  });

  it('calls uncited prose authored text rather than a calculated fact', () => {
    const document = artifactFixture('markdown-v1') as Record<string, unknown>;
    const uncited = ArtifactPayloadSchema.parse({
      ...document,
      blocks: [{ type: 'paragraph', content: [{ type: 'text', value: 'It ran higher.' }] }],
      citations: [],
    });
    const rendering = renderArtifact(uncited, 'Findings', options);
    expect(rendering.notices[0].code).toBe('uncited_narrative');
    expect(rendering.notices[0].status.label).toBe('Authored text');
  });
});

describe('unsupported payloads', () => {
  it('refuses a payload no schema in this build accepts', () => {
    const result = renderStoredPayload(
      artifactFixture('timeseries-unequal-lengths'),
      'Titer',
      options,
      PAYLOAD_SCHEMA_BUILD
    );
    expect(result.supported).toBe(false);
    if (result.supported) throw new Error('unreachable');
    expect(result.reason).toBe('This version of fermPlot cannot display this evidence.');
  });

  it('refuses a payload build this client has no schema for', () => {
    const result = renderStoredPayload(
      artifactFixture('timeseries-v1'),
      'Titer',
      options,
      'artifact-payload-2'
    );
    expect(result.supported).toBe(false);
    if (result.supported) throw new Error('unreachable');
    expect(result.reason).toBe(
      'This evidence was saved by another version of fermPlot and cannot be displayed here.'
    );
  });

  it('renders a payload this build does support', () => {
    const result = renderStoredPayload(
      artifactFixture('timeseries-v1'),
      'Titer',
      options,
      PAYLOAD_SCHEMA_BUILD
    );
    expect(result.supported).toBe(true);
    if (!result.supported) throw new Error('unreachable');
    expect(result.rendering.charts).toHaveLength(1);
  });
});

describe('renderer purity', () => {
  it('renders with the network and browser storage removed', () => {
    const globals = globalThis as Record<string, unknown>;
    const savedFetch = globals.fetch;
    delete globals.fetch;
    Object.defineProperty(globals, 'localStorage', {
      configurable: true,
      get() {
        throw new Error('the renderer read browser storage');
      },
    });
    try {
      const { rendering } = seriesRendering();
      expect(rendering.charts[0].series[0].points).toEqual([
        [0, 1],
        [1, 3],
        [2, 5],
      ]);
      expect(artifactChartOption(rendering.charts[0], options).series).toBeDefined();
    } finally {
      delete (globals as { localStorage?: unknown }).localStorage;
      if (savedFetch !== undefined) globals.fetch = savedFetch;
    }
  });
});

describe('locale and time zone', () => {
  function absoluteFixture() {
    const document = artifactFixture('timeseries-v1') as {
      series: { frame: string }[];
    };
    for (const series of document.series) series.frame = 'absolute';
    return SeriesPayloadSchema.parse(document);
  }

  function renderUnderHostZone(zone: string) {
    const host = process.env.TZ;
    process.env.TZ = zone;
    try {
      const rendering = renderArtifact(absoluteFixture(), 'Titer', options);
      const axis = artifactChartOption(rendering.charts[0], options).xAxis as {
        axisLabel: { formatter: (value: number) => string };
      };
      return {
        table: rendering.tables[0].rows.map((row) => row.cells.map((cell) => cell.text)),
        axis: [0, 1, 2].map((hours) => axis.axisLabel.formatter(hours)),
      };
    } finally {
      process.env.TZ = host;
    }
  }

  it('renders the same table and axis text whatever zone the host is in', () => {
    const utc = renderUnderHostZone('UTC');
    const tokyo = renderUnderHostZone('Asia/Tokyo');
    expect(tokyo).toEqual(utc);
  });

  it('renders every timestamp and clock label in the declared zone', () => {
    const { table, axis } = renderUnderHostZone('Asia/Tokyo');
    expect(table[0][2]).toBe('1 Jan 2026, 00:00:00 UTC');
    expect(table[1][2]).toBe('1 Jan 2026, 01:00:00 UTC');
    expect(axis).toEqual(['1 Jan, 00:00', '1 Jan, 01:00', '1 Jan, 02:00']);
  });
});
