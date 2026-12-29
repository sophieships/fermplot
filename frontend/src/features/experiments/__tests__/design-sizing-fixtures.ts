import { fireEvent, screen } from '@testing-library/react';
import type { RecordedRequest } from '@/__tests__/fetch-stub';
import { jsonResponse } from '@/__tests__/json-response';
import type { SizingRead } from '@/lib/api/endpoints/design-planner';
import { field, pressure } from './design-planner-fixtures';
import { id, snapshot } from './experiment-design-fixtures';

export function openSizing() {
  fireEvent.click(screen.getByRole('button', { name: 'How many runs?' }));
  field(/Temperature Low/, '-1');
  field(/Temperature High/, '1');
  field(/Pressure Low/, '-1');
  field(/Pressure High/, '1');
  field(/Planning model/, 'two_factor_interactions');
  field(/Total capacity/, '64');
  field(/Reserve for confirmation/, '4');
}
export function detect() {
  openSizing();
  field(/Analysis scale/, 'raw');
  field(/Change to detect/, '2');
  field(/Residual SD 1/, '1');
}
export function submit() {
  fireEvent.click(screen.getByRole('button', { name: 'Find run counts' }));
}
const layout = { family: 'full_factorial', allocation: 'balanced', base_count: 4 } as const;
type Metric = NonNullable<SizingRead['intact']['first_found']>['metrics'][number];

export function found(order: number[], metrics: Metric[]): SizingRead['intact'] {
  const count = order.length;
  return {
    digest: String(count).padStart(64, '0'),
    ranges: [{ first: count, last: count, status: 'qualified' }],
    first_found: {
      count,
      layout,
      metrics,
      remaining_capacity: 60 - count,
      residual_df: count - 4,
      pure_error_df: count - 4,
      lack_of_fit_df: 0,
      loss_status: 'estimable',
      runs: order.map((standard_order) => ({
        standard_order,
        center: false,
        settings: {
          [id]: (standard_order - 1) % 4 < 2 ? '-1' : '1',
          [pressure]: standard_order % 2 ? '-1' : '1',
        },
      })),
    },
  };
}

export function response(read = reference, etag = snapshot.etag) {
  return jsonResponse(read, { headers: { ETag: 'W/' + etag } });
}

export function requestedInputs([request]: RecordedRequest[]): SizingRead['inputs'] {
  return request.body as SizingRead['inputs'];
}

export const reference: SizingRead = {
  response_label: null,
  response_unit_symbol: null,
  warnings: [],
  algorithm_version: 1,
  alpha: 0.05,
  errors: 'independent_gaussian_common_sd',
  scope: 'listed_layouts_only',
  inputs: {
    factors: [id, pressure].map((factor_id) => ({ factor_id, low: '-1', high: '1', step: null })),
    term: [id],
    model: 'two_factor_interactions',
    interaction_factor_ids: [],
    capacity: 64,
    reserve: 4,
    seed: 1,
    placement: 'random',
    analysis_scale: 'raw',
    noise: [1],
    pilot: null,
    target: 0.8,
    goal: { kind: 'detection', change: 2 },
  },
  layouts: [layout],
  contrast: 'high_minus_low',
  coefficient_multiplier: 2,
  count_limit: 128,
  scenarios: [{ source: 'declared', sd: 1 }],
  intact: found(
    [8, 12, 1, 9, 6, 7, 4, 11, 5, 2, 10, 3],
    [
      {
        standard_error: 0.5773502692,
        probability: 0.8572901105,
        worst_loss_standard_error: 0.6123724357,
        worst_loss_probability: 0.799111596,
      },
    ]
  ),
  any_one_loss: found(
    [9, 13, 1, 12, 6, 4, 7, 8, 11, 5, 2, 10, 3],
    [
      {
        standard_error: 0.5590169944,
        probability: 0.8882548361,
        worst_loss_standard_error: 0.5951190357,
        worst_loss_probability: 0.8362677907,
      },
    ]
  ),
};
