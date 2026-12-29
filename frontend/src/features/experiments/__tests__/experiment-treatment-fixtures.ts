import type { ApiFetchStub } from '@/__tests__/fetch-stub';
import { jsonResponse } from '@/__tests__/json-response';

export function serveTreatments(api: ApiFetchStub, sizes: readonly number[]) {
  let runNumber = 1;
  const treatments = sizes.map((size, index) => ({
    id: `treatment-${index}`,
    label: `Setpoint ${index}`,
    kind: 'planned',
    factor_values: [],
    run_ids: Array.from({ length: size }, () => `run-${runNumber++}`),
  }));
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
  api.on('get', '/api/experiments/{experiment_id}/treatments', () =>
    jsonResponse({ treatments: entries, total: entries.length, limit: 200, offset: 0 })
  );
}
