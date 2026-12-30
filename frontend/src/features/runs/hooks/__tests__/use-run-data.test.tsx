import { act, renderHook, waitFor } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { deferredBody, stubApiFetch } from '@/__tests__/fetch-stub';
import { makeSample, runDataWireFixture, runPhaseFixture } from '@/__tests__/fixtures/run';
import { testQueryWrapper } from '@/__tests__/query-client';
import type { components } from '@/lib/api/generated/openapi';
import {
  FIXTURE_ACQUISITION_ID,
  fixtureDescriptor,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';
import { useRunData } from '../use-run-data';

type WireRunData = components['schemas']['RunDataResponse'];

const DATA = '/api/runs/{run_id}/data';
const RUN_ID = 'run-1';

function variable(name: string): WireRunData['variables'][number] {
  return {
    acquisition_id: FIXTURE_ACQUISITION_ID,
    descriptor: fixtureDescriptor(),
    observation_origins: [fixtureOrigin(0), fixtureOrigin(1)],
    series_id: name,
    variable_name: name,
    variable_display_name: name,
    unit: 'g/L',
    times: [0, 6],
    values: [1, 2],
    qualities: ['good', 'good'],
    breaks: [],
    median_interval_hours: 6,
    terminal_gap_reason: null,
    original_point_count: 2,
    downsampled: false,
  };
}

function phAssay(id: string): WireRunData['assay_results'][number] {
  return {
    acquisition_id: FIXTURE_ACQUISITION_ID,
    descriptor: fixtureDescriptor(),
    metric_code: 'pH',
    metric_display_name: 'pH',
    canonical_status: 'converted',
    unit_symbol: 'g/L',
    positions: [0],
    ids: [id],
    sample_ids: ['sample-1'],
    observation_origins: [fixtureOrigin()],
    reported_values: [7],
    canonical_values: [7],
    qualities: ['good'],
    censoring: [null],
  };
}

function dataset(revision: string, overrides: Partial<WireRunData> = {}): WireRunData {
  return runDataWireFixture({
    data_revision: revision,
    unified_time: [0, 6],
    variables: ['TEMP', 'OD600', 'DO', 'pH'].map(variable),
    samples: [makeSample({ id: revision, sample_code: revision })],
    assay_results: [phAssay(revision)],
    sample_total: 1,
    assay_result_total: 1,
    assay_censored_results: [phAssay(`${revision}-censored`)],
    assay_censored_total: 1,
    events: [
      {
        id: revision,
        event_type: 'inoculation',
        event_kind: 'inoculation',
        event_ts_utc: null,
        time_source: 'manual',
        description: null,
        created_at: '2026-08-01T00:00:00Z',
        created_by: null,
      },
    ],
    phases: [runPhaseFixture({ id: revision })],
    ...overrides,
  });
}

describe('atomic scientific datasets', () => {
  it('reuses discovery for all plotted metrics and reads a narrower selection separately', async () => {
    const api = stubApiFetch();
    api.on('get', DATA, dataset('0'));
    const { result, rerender } = renderHook(
      (metrics: [string, ...string[]] | undefined) => useRunData(RUN_ID, '0', { metrics }),
      { wrapper: testQueryWrapper(), initialProps: undefined }
    );
    await waitFor(() => expect(result.current.data?.variables).toHaveLength(4));

    rerender(['TEMP', 'OD600', 'DO', 'pH']);
    expect(api.requestsTo('get', DATA)).toHaveLength(1);
    rerender(['pH']);
    await waitFor(() => expect(api.requestsTo('get', DATA)).toHaveLength(2));
    expect(api.lastRequest('get', DATA).query.getAll('metrics')).toEqual(['pH']);
    for (const { pathParams } of api.requestsTo('get', DATA)) {
      expect(pathParams).toEqual({ run_id: RUN_ID });
    }
  });

  it('retains withheld signal diagnostics when the visible plot selects another metric', async () => {
    const withheld: WireRunData['eligibility_exclusions'] = [
      {
        run_id: RUN_ID,
        acquisition_id: null,
        measurement_type_id: '00000000-0000-0000-0000-000000000002',
        variable_name: 'ph',
        unit_id: null,
        unit: null,
        ineligibility_reason: 'reported_unit_missing',
        count: 193,
      },
    ];
    stubApiFetch().on('get', DATA, ({ query }) =>
      dataset('0', { eligibility_exclusions: query.has('metrics') ? [] : withheld })
    );
    const { result } = renderHook(() => useRunData(RUN_ID, '0', { metrics: ['glucose'] }), {
      wrapper: testQueryWrapper(),
    });

    await waitFor(() => expect(result.current.data?.eligibility_exclusions).toHaveLength(0));
    await waitFor(() =>
      expect(result.current.availableExclusions).toMatchObject([
        { ineligibility_reason: 'reported_unit_missing', count: 193 },
      ])
    );
  });

  it.each([
    ['older', ['1', '2']],
    ['newer', ['2', '1']],
  ] as const)(
    'keeps every companion with its curves when the %s read resolves first',
    async (_case, order) => {
      const pending = { '1': deferredBody<WireRunData>(), '2': deferredBody<WireRunData>() };
      const api = stubApiFetch();
      api.on('get', DATA, ({ query }) => {
        const revision = query.get('rev');
        return revision === '1' || revision === '2' ? pending[revision].response : dataset('0');
      });
      const { result, rerender } = renderHook((revision: string) => useRunData(RUN_ID, revision), {
        wrapper: testQueryWrapper(),
        initialProps: '0',
      });
      function expectRevision(revision: string) {
        const { data, overlay } = result.current;
        expect(data?.data_revision).toBe(revision);
        expect(overlay.samples.map((sample) => sample.sample_code)).toEqual([revision]);
        expect(overlay.results.map((assay) => assay.id)).toEqual([
          revision,
          `${revision}-censored`,
        ]);
        expect(data?.events[0].id).toBe(revision);
        expect(data?.phases[0].id).toBe(revision);
      }
      await waitFor(() => expectRevision('0'));

      for (const revision of ['1', '2']) {
        rerender(revision);
        await waitFor(() => expect(api.lastRequest('get', DATA).query.get('rev')).toBe(revision));
      }
      expectRevision('0');

      for (const revision of order) {
        await act(async () => pending[revision].resolve(dataset(revision)));
        if (revision === '1' && order[0] === '1') expectRevision('0');
        else await waitFor(() => expectRevision('2'));
      }
      expectRevision('2');
    }
  );
});
