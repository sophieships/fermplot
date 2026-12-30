import { describe, expect, it } from 'vitest';
import { artifactFixture, artifactRenderOptions as options } from '@/__tests__/artifact-fixtures';
import {
  ArtifactPayloadSchema,
  KpiPayloadSchema,
  PAYLOAD_SCHEMA_BUILD,
  SeriesPayloadSchema,
} from '@/lib/validation/artifacts.schema';
import { artifactChartOption } from '../artifact-chart-option';
import { renderArtifact, renderStoredPayload } from '../render-artifact';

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
    expect(facts.Points).toBe('6 of 6 eligible points retained');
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
