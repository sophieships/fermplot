import { act, renderHook } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import { testQueryWrapper } from '@/__tests__/query-client';
import { useApproveAccessRequest } from '@/features/access-requests/hooks/use-access-requests';
import { useArtifactCommand } from '@/features/artifacts/hooks/use-artifact-command';
import { proposal } from '@/features/experiments/__tests__/design-planner-fixtures';
import { id, snapshot } from '@/features/experiments/__tests__/experiment-design-fixtures';
import { useReviseAnalysisPlan } from '@/features/experiments/hooks/use-analysis-plan';
import { usePlannerAdoption } from '@/features/experiments/hooks/use-planner-adoption';
import { useMappingCommand } from '@/features/runs/hooks/use-mapping-command';
import { useIngestionCommand } from '../use-ingestion-command';

vi.mock('@/providers/auth-provider', () => import('@/__tests__/auth-provider-mock'));

afterEach(() => {
  vi.unstubAllGlobals();
});

async function expectRecovery(submit: (attempt: number) => unknown) {
  const fetch = vi
    .fn<typeof globalThis.fetch>()
    .mockRejectedValueOnce(new TypeError('Lost reply'))
    .mockResolvedValueOnce(jsonResponse({ detail: { code: 'command_busy' } }, { status: 409 }))
    .mockResolvedValueOnce(jsonResponse({}, { status: 429 }))
    .mockResolvedValueOnce(jsonResponse({}, { status: 422 }));
  vi.stubGlobal('fetch', fetch);
  for (let attempt = 0; attempt < 4; attempt++) {
    await act(async () => {
      await submit(attempt);
    });
  }
  const requests = fetch.mock.calls.map(([url, init]) => {
    const headers = new Headers(init?.headers);
    return {
      url,
      body: init?.body,
      key: headers.get('Idempotency-Key'),
      etag: headers.get('If-Match'),
    };
  });
  expect(requests[0].key).toMatch(/^ui-/);
  expect(requests).toEqual(Array(4).fill(requests[0]));
}

it('recovers an artifact refresh through contention and rate limiting', async () => {
  const { result } = renderHook(() => useArtifactCommand(id), { wrapper: testQueryWrapper() });
  await expectRecovery(() => result.current.refresh(id, `"artifact:${id}:1"`));
});

it('recovers an analysis plan revision through contention and rate limiting', async () => {
  const { result } = renderHook(() => useReviseAnalysisPlan(id), { wrapper: testQueryWrapper() });
  await expectRecovery(() =>
    result.current.revise(
      { document: { schema_version: 1 }, change_reason: 'protocol_update' },
      snapshot.etag
    )
  );
});

it('keeps the original adoption reason through contention and rate limiting', async () => {
  const { result } = renderHook(() => usePlannerAdoption(id, vi.fn()), {
    wrapper: testQueryWrapper(),
  });
  act(() =>
    result.current.begin(
      {
        proposal,
        digest: 'a'.repeat(64),
        etag: snapshot.etag,
        columns: [],
        responseLabel: 'Yield',
        warnings: [],
        request: {
          factors: [{ factor_id: id, low: '1', high: '2' }],
          term: [id],
          capacity: 4,
          count: 2,
          noise: 1,
          effect: 2,
        },
      },
      document.createElement('button')
    )
  );
  await expectRecovery((attempt) => result.current.submit(attempt === 0 ? 'Compare yield' : ''));
});

it('recovers an access approval through contention and rate limiting', async () => {
  const { result } = renderHook(useApproveAccessRequest, { wrapper: testQueryWrapper() });
  await expectRecovery(() => result.current.approve(id, { workspace_name: 'Lab' }));
});

it('recovers an ingestion retry through contention and rate limiting', async () => {
  const { result } = renderHook(useIngestionCommand, { wrapper: testQueryWrapper() });
  await expectRecovery(() => result.current.retry(id));
});

it('recovers a mapping confirmation through contention and rate limiting', async () => {
  const { result } = renderHook(useMappingCommand, { wrapper: testQueryWrapper() });
  await expectRecovery(() => result.current.confirm(id));
});
