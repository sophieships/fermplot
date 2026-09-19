import { describe, expect, it } from 'vitest';
import {
  artifactFixture,
  artifactFixtureNames,
  REFUSED_FIXTURES,
  SUPPORTED_FIXTURES,
} from '@/__tests__/artifact-fixtures';
import {
  ArtifactPayloadSchema,
  ArtifactReadSchema,
  ArtifactSpecSchema,
  KpiPayloadSchema,
  SeriesPayloadSchema,
} from '../artifacts.schema';
import { TableQuerySchema, SeriesQuerySchema } from '../scientific-queries.schema';

describe('shared payload fixtures', () => {
  it('classifies every fixture the backend publishes', () => {
    expect(artifactFixtureNames()).toEqual([...SUPPORTED_FIXTURES, ...REFUSED_FIXTURES].sort());
  });

  it.each(SUPPORTED_FIXTURES)('accepts %s exactly as the backend stores it', (name) => {
    const document = artifactFixture(name) as { kind: string };
    const payload = ArtifactPayloadSchema.parse(document);
    expect(payload.kind).toBe(document.kind);
  });

  it.each(REFUSED_FIXTURES)('refuses %s', (name) => {
    expect(ArtifactPayloadSchema.safeParse(artifactFixture(name)).success).toBe(false);
  });

  it('preserves frozen response payloads without inserting live refresh fields', () => {
    const document = artifactFixture('response-table-v1');
    expect(ArtifactPayloadSchema.parse(document)).toEqual(document);
  });

  it('keeps every series coordinate equal in length and ordered by time', () => {
    const payload = SeriesPayloadSchema.parse(artifactFixture('timeseries-v1'));
    expect(payload.series).toHaveLength(2);
    for (const series of payload.series) {
      expect(series.times).toHaveLength(series.retained_point_count);
      expect(series.values).toHaveLength(series.retained_point_count);
      expect(series.qualities).toHaveLength(series.retained_point_count);
      expect(series.gap_after).toHaveLength(series.retained_point_count);
      expect([...series.times].sort((a, b) => a - b)).toEqual(series.times);
      expect(series.original_point_count).toBe(
        series.retained_point_count + series.excluded_point_count
      );
    }
  });

  it('pins every contributor a KPI counted as eligible', () => {
    const kpi = KpiPayloadSchema.parse(artifactFixture('kpi-v1'));
    expect(kpi.statistic).toBe('mean');
    expect(kpi.value).toBe(4.5);
    expect(kpi.contributors).toHaveLength(kpi.eligible_count);
    for (const contributor of kpi.contributors) {
      expect(contributor.analysis_run_id).toMatch(/^[0-9a-f-]{36}$/);
      expect(contributor.input_manifest_id).toMatch(/^[0-9a-f-]{36}$/);
    }
  });
});

describe('artifact reads', () => {
  it('accepts an artifact a delegated credential created', () => {
    const read = ArtifactReadSchema.parse({
      id: '11111111-1111-4111-8111-111111111111',
      kind: 'markdown:v1',
      title: 'Weekly findings',
      state: 'active',
      record_revision: 1,
      version_count: 1,
      head_version_id: '22222222-2222-4222-8222-222222222222',
      head_materialization_id: null,
      creator: {
        principal_id: '66666666-6666-4666-8666-666666666666',
        principal_type: 'service',
        actor_name: 'Report agent',
        credential_kind: 'delegated',
      },
      created_at: '2026-09-02T00:00:00Z',
      archived_at: null,
      freshness: null,
    });
    expect(read.creator.credential_kind).toBe('delegated');
  });
});

describe('artifact specifications', () => {
  const seriesQuery = {
    kind: 'series' as const,
    series_representation: 'acquisition-v1' as const,
    run_ids: ['64810e7e-e135-4bac-88bb-76d9e68a1663'],
  };
  const tableQuery = {
    kind: 'table' as const,
    experiment_id: '7f2bcdaa-787f-49f6-8a05-9d44dd3f7699',
  };

  it('refuses a repeated run in a series selection', () => {
    const repeated = { ...seriesQuery, run_ids: [...seriesQuery.run_ids, ...seriesQuery.run_ids] };
    expect(SeriesQuerySchema.safeParse(repeated).success).toBe(false);
  });

  it('refuses an inverted interval', () => {
    const inverted = { ...seriesQuery, start_hours: 10, end_hours: 2 };
    expect(SeriesQuerySchema.safeParse(inverted).success).toBe(false);
  });

  it('refuses a role-scoped count KPI and a block-less range count', () => {
    const base = {
      kind: 'kpi:v1' as const,
      title: 'Eligible runs',
      query: tableQuery,
      response_id: '0e7c0c0b-d266-4b06-829d-9607ec6c5481',
    };
    expect(
      ArtifactSpecSchema.safeParse({
        ...base,
        statistic: 'eligible_count',
        sample_role: 'treatment',
      }).success
    ).toBe(false);
    expect(ArtifactSpecSchema.safeParse({ ...base, statistic: 'within_range_count' }).success).toBe(
      false
    );
    expect(
      ArtifactSpecSchema.safeParse({
        ...base,
        statistic: 'within_range_count',
        block_label: 'B1',
      }).success
    ).toBe(true);
  });

  it('refuses a narrative node the backend has no schema for', () => {
    const spec = {
      kind: 'markdown:v1' as const,
      title: 'Findings',
      blocks: [{ type: 'paragraph', content: [{ type: 'link', href: 'https://example.test' }] }],
    };
    expect(ArtifactSpecSchema.safeParse(spec).success).toBe(false);
  });

  it('accepts a timeseries definition and keeps its declared presentation', () => {
    const spec = ArtifactSpecSchema.parse({
      kind: 'timeseries:v1',
      title: 'Titer',
      query: { ...seriesQuery, point_budget: 250, quality: ['good'] },
    });
    expect(spec.kind).toBe('timeseries:v1');
    if (spec.kind !== 'timeseries:v1') throw new Error('unreachable');
    expect(spec.query.point_budget).toBe(250);
    expect(spec.query.quality).toEqual(['good']);
  });
});

it('accepts typed table controls without inserting them into historical queries', () => {
  const experiment_id = 'aaaaaaaa-1111-4222-8333-444444444444';
  const legacy = TableQuerySchema.parse({ kind: 'table', experiment_id });
  expect(legacy).not.toHaveProperty('condition_kind');
  expect(legacy).not.toHaveProperty('sort');
  const controls = {
    condition_kind: 'recorded',
    factor_version_ids: [experiment_id],
    sort: { kind: 'factor', factor_version_id: experiment_id, direction: 'desc' },
    group_by: 'treatment',
    value_filter: {
      kind: 'factor',
      factor_version_id: experiment_id,
      operator: 'gte',
      value: '12345678901234567890.25',
    },
  };
  expect(TableQuerySchema.parse({ ...legacy, ...controls })).toEqual({ ...legacy, ...controls });
  expect(TableQuerySchema.safeParse({ ...legacy, ...controls, condition_kind: null }).success).toBe(
    false
  );
  expect(TableQuerySchema.safeParse({ ...legacy, ...controls, direction: 'desc' }).success).toBe(
    false
  );
  for (const value of ['NaN', 'Infinity', '1'.repeat(129), 2]) {
    expect(
      TableQuerySchema.safeParse({
        ...legacy,
        ...controls,
        value_filter: { ...controls.value_filter, value },
      }).success
    ).toBe(false);
  }
  expect(
    ArtifactSpecSchema.safeParse({
      kind: 'kpi:v1',
      title: 'KPI',
      query: { ...legacy, ...controls },
      response_id: experiment_id,
      statistic: 'mean',
    }).success
  ).toBe(false);
});
