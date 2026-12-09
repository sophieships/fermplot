// @vitest-environment happy-dom

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import { ids, run, study } from '@/features/experiments/__tests__/study-results-fixtures';
import type { CompletionSnapshotDetail } from '@/lib/api/endpoints/experiment-actions';
import { experimentActionsAPI } from '@/lib/api/endpoints/experiment-actions';
import { CompletionAcknowledgmentDetailSchema } from '../experiment-actions.schema';

const mockFetch = vi.fn<typeof fetch>();
beforeEach(() => {
  mockFetch.mockReset();
  vi.stubGlobal('fetch', mockFetch);
});
afterEach(() => vi.unstubAllGlobals());

const snapshotId = ids.experiment;

const detail: Omit<CompletionSnapshotDetail, 'response_manifest'> = {
  id: snapshotId,
  experiment_id: ids.experiment,
  record_revision: '7',
  context_revision: '3',
  conclusion: 'Documented missing preparation.',
  change_id: snapshotId,
  receipt_id: snapshotId,
  actor: 'Scientist',
  actor_principal_id: snapshotId,
  reason: null,
  digest: 'a'.repeat(64),
  created_at: '2026-09-05T00:00:00Z',
  context: {
    schema_version: 1,
    catalogue_epoch: '3',
    experiment: {
      id: ids.experiment,
      name: 'Study',
      record_revision: '7',
      context_revision: '3',
    },
    design_units: [],
    conditions: [],
    factors: [],
    factor_versions: [],
    catalogue_units: [],
    runs: [],
  },
  effects_captures: [],
  scalar_pins: { pins: [], total: 0, limit: 50, offset: 0 },
};

describe('completion response manifest', () => {
  it('reads a version 1 milestone as the unavailable state', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({
        ...detail,
        response_manifest: {
          schema_version: 1,
          availability: 'responses_unavailable',
          responses: [],
        },
      } satisfies CompletionSnapshotDetail)
    );
    const parsed = await experimentActionsAPI.snapshot(ids.experiment, snapshotId, 0);
    expect(parsed.response_manifest.availability).toBe('responses_unavailable');
  });

  it('reads a version 3 milestone as the frozen matrix with its pinned lineage', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({
        ...detail,
        response_manifest: {
          schema_version: 3,
          availability: 'prepared',
          acknowledge_incomplete: true,
          incomplete_reasons: ['uncomputed_response'],
          matrix: study({ rows: [run()] }),
          effects: [
            { response_id: ids.response, capture_id: null, refusal: 'effects_unavailable' },
          ],
        },
        scalar_pins: {
          pins: [
            {
              snapshot_id: snapshotId,
              response_id: ids.response,
              run_id: ids.run,
              spec_version_id: ids.specVersion,
              analysis_run_id: ids.analysisRun,
              analysis_result_id: ids.analysisResult,
              input_manifest_id: ids.manifest,
            },
          ],
          total: 1,
          limit: 50,
          offset: 0,
        },
      })
    );
    const parsed = await experimentActionsAPI.snapshot(ids.experiment, snapshotId, 0);
    if (parsed.response_manifest.schema_version !== 3) throw new Error('expected a v3 manifest');
    expect(parsed.response_manifest.matrix.rows[0].cells[0].analysis_run_id).toBe(ids.analysisRun);
    expect(parsed.scalar_pins.pins[0].input_manifest_id).toBe(ids.manifest);
  });

  it('refuses a version 3 manifest carrying unknown stored reasons', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({
        ...detail,
        response_manifest: {
          schema_version: 3,
          availability: 'prepared',
          acknowledge_incomplete: false,
          incomplete_reasons: ['not_a_reason'],
          matrix: study(),
          effects: [],
        },
      })
    );
    await expect(
      experimentActionsAPI.snapshot(ids.experiment, snapshotId, 0)
    ).rejects.toMatchObject({
      name: 'ValidationError',
      message: 'Response validation failed',
    });
  });
});

describe('completion acknowledgment refusal', () => {
  it('reads every completion acknowledgment reason and refuses an empty list', () => {
    const reasons = ['unexecuted_units', 'stale_response'];
    expect(
      CompletionAcknowledgmentDetailSchema.parse({
        code: 'completion_acknowledgment_required',
        reasons,
      }).reasons
    ).toEqual(reasons);
    expect(
      CompletionAcknowledgmentDetailSchema.safeParse({
        code: 'completion_acknowledgment_required',
        reasons: [],
      }).success
    ).toBe(false);
  });
});
