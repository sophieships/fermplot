'use client';

import { useQuery } from '@tanstack/react-query';
import { useMemo } from 'react';
import { metricQuery } from '@/hooks/use-metric-search';
import type { UnitSummary } from '@/lib/validation/units.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { useUnitList } from './use-unit-symbols';

const NO_UNITS: readonly UnitSummary[] = [];

function rootUnitId(unit: UnitSummary, byId: ReadonlyMap<string, UnitSummary>): string {
  const seen = new Set<string>();
  let current = unit;
  while (current.base_unit_id !== null && !seen.has(current.id)) {
    seen.add(current.id);
    const base = byId.get(current.base_unit_id);
    if (base === undefined) return current.base_unit_id;
    current = base;
  }
  return current.id;
}

/**
 * The units that convert to the metric's canonical unit, the canonical unit included, or
 * every unit for a metric with no canonical unit.
 */
export function useCompatibleUnits(metricCode: string | null): readonly UnitSummary[] {
  const { scopeKey } = useCurrentUser();
  const units = useUnitList();
  const metric = useQuery({
    ...metricQuery(scopeKey, metricCode ?? ''),
    enabled: metricCode !== null,
  });
  const canonicalId = metric.data && (metric.data.default_unit_id ?? null);

  return useMemo(() => {
    if (units === undefined || canonicalId === undefined) return NO_UNITS;
    if (canonicalId === null) return units;
    const byId = new Map(units.map((unit) => [unit.id, unit]));
    const canonical = byId.get(canonicalId);
    if (canonical === undefined) return NO_UNITS;
    const root = rootUnitId(canonical, byId);
    return units.filter((unit) => rootUnitId(unit, byId) === root);
  }, [units, canonicalId]);
}
