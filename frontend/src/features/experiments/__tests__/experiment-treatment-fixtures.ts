import type { ApiFetchStub } from '@/__tests__/fetch-stub';

export function serveTreatments(api: ApiFetchStub, sizes: readonly number[]) {
  let runNumber = 1;
  const treatments = sizes.map((size, index) => ({
    id: `treatment-${index}`,
    label: `Setpoint ${index}`,
    kind: 'planned' as const,
    factor_values: [],
    run_ids: Array.from({ length: size }, () => `run-${runNumber++}`),
  }));
  const entries = [
    ...treatments,
    {
      id: 'ref',
      label: 'Reference',
      kind: 'reference_run' as const,
      factor_values: [],
      run_ids: ['reference'],
    },
  ];
  api.on('get', '/api/experiments/{experiment_id}/treatments', () => ({
    treatments: entries,
    total: entries.length,
    limit: 200,
    offset: 0,
  }));
}
