import { experimentDesignAPI, type PlannedUnit } from '@/lib/api/endpoints/experiment-design';

export async function plannedUnits(id: string, signal: AbortSignal) {
  const units: PlannedUnit[] = [];
  const page = () =>
    experimentDesignAPI.units(id, { limit: 200, offset: units.length }, { signal });
  const first = await page();
  units.push(...first.data.units);
  while (units.length < first.data.total) {
    const next = await page();
    if (next.etag !== first.etag) throw new Error('The design changed. Reload the units.');
    units.push(...next.data.units);
  }
  return { units, etag: first.etag };
}
