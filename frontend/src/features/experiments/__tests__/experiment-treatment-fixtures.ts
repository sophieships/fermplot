import { vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';

export function serveTreatments(experimentId: string, sizes: readonly number[]) {
  let runNumber = 1;
  const treatments = sizes.map((size, index) => ({
    id: `treatment-${index}`,
    label: `Setpoint ${index}`,
    kind: 'planned',
    factor_values: [],
    run_ids: Array.from({ length: size }, () => `run-${runNumber++}`),
  }));
  const fetchTreatments = vi.fn<typeof fetch>(async (url) => {
    if (new URL(String(url)).pathname !== `/api/experiments/${experimentId}/treatments`) {
      return jsonResponse({}, { status: 404 });
    }
    const entries = [
      ...treatments,
      {
        id: 'ref',
        label: 'Reference',
        kind: 'reference_run',
        factor_values: [],
        run_ids: ['reference'],
      },
    ];
    return jsonResponse({ treatments: entries, total: entries.length, limit: 200, offset: 0 });
  });
  vi.stubGlobal('fetch', fetchTreatments);
}
