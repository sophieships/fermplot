import { QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { makeAssay, makeSample, runPhaseFixture } from '@/__tests__/fixtures/run';
import { createTestQueryClient } from '@/__tests__/query-client';
import { TestAuthProvider } from '@/__tests__/test-app';
import { fourUnitRun } from '@/components/charts/__tests__/fixtures/synthetic-runs';
import { type RunDataResponse, runsAPI } from '@/lib/api/endpoints/runs';
import { useRunData } from '../use-run-data';

vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({ runsAPI: { getData: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/runs')
    >
);

function dataset(revision: string): RunDataResponse {
  return {
    ...fourUnitRun,
    data_revision: revision,
    samples: [makeSample({ id: revision, sample_code: revision })],
    assay_results: [makeAssay({ id: revision })],
    sample_total: 1,
    assay_result_total: 1,
    assay_censored_results: [makeAssay({ id: `${revision}-censored` })],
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
  };
}

beforeEach(() => vi.clearAllMocks());

describe('atomic scientific datasets', () => {
  it('reuses discovery for all plotted metrics and reads a narrower selection separately', async () => {
    const full = dataset('0');
    vi.mocked(runsAPI.getData).mockResolvedValue(full);
    const client = createTestQueryClient();
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>
        <TestAuthProvider>{children}</TestAuthProvider>
      </QueryClientProvider>
    );
    const { result, rerender } = renderHook(
      (metrics: [string, ...string[]] | undefined) => useRunData(full.run_id, '0', { metrics }),
      { wrapper, initialProps: undefined }
    );
    await waitFor(() => expect(result.current.data?.variables).toHaveLength(4));

    rerender(['TEMP', 'OD600', 'DO', 'pH']);
    expect(runsAPI.getData).toHaveBeenCalledTimes(1);
    rerender(['pH']);
    await waitFor(() => expect(runsAPI.getData).toHaveBeenCalledTimes(2));
    expect(runsAPI.getData).toHaveBeenLastCalledWith(
      full.run_id,
      expect.objectContaining({ metrics: ['pH'] }),
      expect.anything()
    );
  });

  it('retains withheld signal diagnostics when the visible plot selects another metric', async () => {
    const full = dataset('0');
    full.eligibility_exclusions = [
      {
        run_id: full.run_id,
        acquisition_id: null,
        measurement_type_id: '00000000-0000-0000-0000-000000000002',
        variable_name: 'ph',
        unit_id: null,
        unit: null,
        ineligibility_reason: 'reported_unit_missing',
        count: 193,
      },
    ];
    const selected = { ...full, eligibility_exclusions: [] };
    vi.mocked(runsAPI.getData).mockImplementation(async (_id, params) =>
      params?.metrics ? selected : full
    );
    const client = createTestQueryClient();
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>
        <TestAuthProvider>{children}</TestAuthProvider>
      </QueryClientProvider>
    );
    const { result } = renderHook(() => useRunData(full.run_id, '0', { metrics: ['glucose'] }), {
      wrapper,
    });
    await waitFor(() => expect(result.current.data?.eligibility_exclusions).toHaveLength(0));
    expect(result.current.availableExclusions).toMatchObject([
      { ineligibility_reason: 'reported_unit_missing', count: 193 },
    ]);
  });

  it.each(['older-first', 'newer-first'])(
    'keeps every companion with its curves when %s resolves',
    async (order) => {
      const old = dataset('0');
      const pending = new Map<string, (value: RunDataResponse) => void>();
      vi.mocked(runsAPI.getData).mockImplementation((_runId, params) => {
        if (params?.rev === '0') return Promise.resolve(old);
        return new Promise((resolve) => pending.set(params?.rev ?? '', resolve));
      });
      const client = createTestQueryClient();
      const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>
          <TestAuthProvider>{children}</TestAuthProvider>
        </QueryClientProvider>
      );
      const { result, rerender } = renderHook(
        (revision: string) =>
          useRunData(old.run_id, revision, { catalog: old.catalog_fingerprint }),
        {
          initialProps: '0',
          wrapper,
        }
      );
      await waitFor(() => expect(result.current.data?.data_revision).toBe('0'));
      rerender('1');
      await waitFor(() => expect(pending.has('1')).toBe(true));
      rerender('2');
      await waitFor(() => expect(pending.has('2')).toBe(true));
      expect(result.current.data?.data_revision).toBe('0');
      expect(result.current.overlay.samples.map((sample) => sample.sample_code)).toEqual(['0']);
      expect(result.current.overlay.results.map((assay) => assay.id)).toEqual(['0', '0-censored']);
      const current = dataset('2');
      if (order === 'older-first') {
        await act(async () => pending.get('1')?.(dataset('1')));
        expect(result.current.data?.data_revision).toBe('0');
      }
      await act(async () => pending.get('2')?.(current));
      await waitFor(() => expect(result.current.data?.data_revision).toBe('2'));
      if (order === 'newer-first') await act(async () => pending.get('1')?.(dataset('1')));
      expect(result.current.overlay.samples.map((sample) => sample.sample_code)).toEqual(['2']);
      expect(result.current.overlay.results.map((assay) => assay.id)).toEqual(['2', '2-censored']);
      expect(result.current.data?.events[0].id).toBe('2');
      expect(result.current.data?.phases[0].id).toBe('2');
      expect(result.current.data?.data_revision).toBe('2');
    }
  );
});
