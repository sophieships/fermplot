import { describe, expect, it } from 'vitest';
import { CurationActionSchema, CurationMutationResponseSchema } from '../curation.schema';

const RUN_ID = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const ACTION_ID = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';
const MEASUREMENT_ID = 'cccccccc-cccc-cccc-cccc-cccccccccccc';

const action = {
  id: ACTION_ID,
  action_type: 'mark_invalid',
  status: 'applied',
  actor: 'curator',
  affected_count: 1,
  affected_measurement_ids: [MEASUREMENT_ID],
};

describe('curation mutation response', () => {
  it('parses ordered run revisions for plot-changing actions', () => {
    const parsed = CurationMutationResponseSchema.parse({
      ...action,
      run_data_revisions: [{ run_id: RUN_ID, data_revision: '12' }],
    });
    expect(parsed.run_data_revisions).toEqual([{ run_id: RUN_ID, data_revision: '12' }]);
  });

  it('keeps historical and deviation action shapes revision-free', () => {
    expect(CurationActionSchema.parse(action)).not.toHaveProperty('run_data_revisions');
    expect(() => CurationMutationResponseSchema.parse(action)).toThrow();
  });
});
