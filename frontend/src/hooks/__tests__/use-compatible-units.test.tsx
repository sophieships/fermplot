import { renderHook } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { createTestQueryClient, testQueryWrapper } from '@/__tests__/query-client';
import { gasFlowUnits } from '@/__tests__/test-utils';
import { metricQuery } from '@/hooks/use-metric-search';
import type { UnitSummary } from '@/lib/api/endpoints/units';
import { unitsKey } from '@/lib/run-query-keys';
import { useCompatibleUnits } from '../use-compatible-units';

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'person:workspace' }),
}));

it('offers hourly references for an hourly column even when minute references share the root', () => {
  const client = createTestQueryClient();
  const [root, hourly] = gasFlowUnits;
  client.setQueryData(unitsKey(), gasFlowUnits);
  const { queryKey } = metricQuery('person:workspace', 'airflow_lpm');
  client.setQueryDefaults(queryKey, { staleTime: Infinity });
  client.setQueryData(queryKey, { default_unit_id: root.id });

  const { result, rerender } = renderHook<readonly UnitSummary[], { ids: string[] | null }>(
    ({ ids }) => useCompatibleUnits('airflow_lpm', ids),
    { initialProps: { ids: [root.id, hourly.id] }, wrapper: testQueryWrapper(client) }
  );

  expect(result.current.map((unit) => unit.symbol)).toEqual(['mol/h', 'SL/h 20°C 1 atm']);
  rerender({ ids: [] });
  expect(result.current.map((unit) => unit.symbol)).toEqual([]);
  rerender({ ids: null });
  expect(result.current.map((unit) => unit.symbol)).toEqual([
    'mol/h',
    'SL/h 20°C 1 atm',
    'SL/min 20°C 1 atm',
  ]);
});
