'use client';

import { useQuery } from '@tanstack/react-query';
import { unitsAPI } from '@/lib/api/endpoints/units';
import { logError } from '@/lib/error-utils';

const NO_SYMBOLS: ReadonlyMap<string, string> = new Map();

/**
 * Unit symbols by unit id, for the one thing the metrics catalog cannot say.
 *
 * `GET /api/metrics` returns `default_unit_id` and no symbol, so a picker row that wants
 * to print `g/L` beside a metric has to resolve it here. No workspace in the key: units
 * are global (`docs/contracts/workspace-ownership.md`). A failure leaves the picker rows
 * without units rather than empty.
 */
export function useUnitSymbols(): ReadonlyMap<string, string> {
  const { data } = useQuery({
    queryKey: ['units'],
    queryFn: async () => {
      try {
        return await unitsAPI.list();
      } catch (error) {
        logError(error, { operation: 'fetchUnits' });
        throw error;
      }
    },
    staleTime: 30 * 60 * 1000,
    select: (units) => new Map(units.map((unit) => [unit.id, unit.symbol])),
  });
  return data ?? NO_SYMBOLS;
}
