'use client';

import { useQuery } from '@tanstack/react-query';
import { unitsAPI } from '@/lib/api/endpoints/units';
import { unitsKey } from '../lib/query-keys';

const NO_SYMBOLS: ReadonlyMap<string, string> = new Map();

const unitsQuery = {
  queryKey: unitsKey(),
  queryFn: () => unitsAPI.list(),
  staleTime: 30 * 60 * 1000,
};

interface UnitCatalogue {
  symbols: ReadonlyMap<string, string>;
  error: unknown;
  loading: boolean;
  refetch: () => void;
}

export function useUnitList() {
  return useQuery(unitsQuery).data;
}

export function useUnitCatalogue(): UnitCatalogue {
  const { data, error, isPending, refetch } = useQuery({
    ...unitsQuery,
    select: (units) => new Map(units.map((unit) => [unit.id, unit.symbol])),
  });
  return { symbols: data ?? NO_SYMBOLS, error, loading: isPending, refetch: () => void refetch() };
}

export function useUnitSymbols(): ReadonlyMap<string, string> {
  return useUnitCatalogue().symbols;
}
