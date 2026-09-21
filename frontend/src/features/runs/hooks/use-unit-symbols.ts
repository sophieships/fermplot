'use client';

import { useQuery } from '@tanstack/react-query';
import { unitsAPI } from '@/lib/api/endpoints/units';

const NO_SYMBOLS: ReadonlyMap<string, string> = new Map();

// No workspace in the key: units are global (`docs/contracts/workspace-ownership.md`).
export function useUnitSymbols(): ReadonlyMap<string, string> {
  const { data } = useQuery({
    queryKey: ['units'],
    queryFn: () => unitsAPI.list(),
    staleTime: 30 * 60 * 1000,
    select: (units) => new Map(units.map((unit) => [unit.id, unit.symbol])),
  });
  return data ?? NO_SYMBOLS;
}
