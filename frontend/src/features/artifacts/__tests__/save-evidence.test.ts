import { describe, expect, it } from 'vitest';
import { artifactFixture } from '@/__tests__/artifact-fixtures';
import { ResponseTablePayloadSchema } from '@/lib/validation/artifacts.schema';
import { buildArtifactSpec, specToDraft } from '../lib/artifact-drafts';
import { resultsEvidenceDraft } from '../lib/save-evidence';

describe('save evidence from the study results matrix', () => {
  const matrix = ResponseTablePayloadSchema.parse(artifactFixture('response-table-v1')).matrix;

  it('retains typed controls through saving and reopening a table definition', () => {
    const controls = {
      condition_kind: 'planned' as const,
      factor_version_ids: [],
      sort: {
        kind: 'response' as const,
        response_id: matrix.responses[0].id,
        direction: 'desc' as const,
      },
      value_filter: {
        kind: 'response' as const,
        response_id: matrix.responses[0].id,
        operator: 'gte' as const,
        value: '2.5',
      },
      group_by: 'treatment' as const,
    };
    const selected = {
      ...matrix,
      selection: {
        ...matrix.selection,
        sort_response_id: null,
        direction: 'asc' as const,
        ...controls,
      },
    };
    const { draft } = resultsEvidenceDraft({
      experimentId: matrix.experiment_id,
      matrix: selected,
      title: 'Filtered table',
    });
    const expected = {
      valid: true,
      spec: {
        kind: 'response_table:v1',
        schema_version: 1,
        title: 'Filtered table',
        query: {
          kind: 'table',
          experiment_id: '7f2bcdaa-787f-49f6-8a05-9d44dd3f7699',
          response_ids: ['0e7c0c0b-d266-4b06-829d-9607ec6c5481'],
          run_ids: ['64810e7e-e135-4bac-88bb-76d9e68a1663', '3f54e5fe-b557-4c42-8ee3-fd0e52d5ba77'],
          reference_run_ids: [],
          limit: 50,
          offset: 0,
          sort_response_id: null,
          direction: 'asc',
          condition_kind: 'planned',
          factor_version_ids: [],
          sort: {
            kind: 'response',
            response_id: '0e7c0c0b-d266-4b06-829d-9607ec6c5481',
            direction: 'desc',
          },
          value_filter: {
            kind: 'response',
            response_id: '0e7c0c0b-d266-4b06-829d-9607ec6c5481',
            operator: 'gte',
            value: '2.5',
          },
          group_by: 'treatment',
        },
      },
    };
    const built = buildArtifactSpec(draft);
    expect(built).toEqual(expected);
    if (!built.valid) throw new Error('Expected a valid definition');
    expect(buildArtifactSpec(specToDraft(built.spec))).toEqual(expected);
  });

  it('carries the page the reader is looking at', () => {
    const { draft, refusals } = resultsEvidenceDraft({
      experimentId: matrix.experiment_id,
      matrix,
      title: 'Artifact study responses',
    });
    expect(refusals).toEqual([]);
    const built = buildArtifactSpec(draft);
    if (!built.valid || built.spec.kind !== 'response_table:v1') throw new Error('unreachable');
    expect(built.spec.query.experiment_id).toBe('7f2bcdaa-787f-49f6-8a05-9d44dd3f7699');
    expect(built.spec.query.run_ids).toEqual([
      '64810e7e-e135-4bac-88bb-76d9e68a1663',
      '3f54e5fe-b557-4c42-8ee3-fd0e52d5ba77',
    ]);
    expect(built.spec.query.response_ids).toEqual(['0e7c0c0b-d266-4b06-829d-9607ec6c5481']);
    expect(built.spec.query.limit).toBe(50);
    expect(built.spec.query.offset).toBe(0);
    expect(built.spec.query.direction).toBe('asc');
  });

  it('refuses to pin a cohort the view did not choose', () => {
    const { draft, refusals } = resultsEvidenceDraft({
      experimentId: matrix.experiment_id,
      matrix: { ...matrix, selection: { ...matrix.selection, run_ids: null } },
      title: 'Artifact study responses',
    });
    expect(refusals).toHaveLength(1);
    expect(refusals[0]).toContain("experiment's own cohort");
    expect(refusals[0]).toContain('2 run IDs on screen');
    const built = buildArtifactSpec(draft);
    if (!built.valid || built.spec.kind !== 'response_table:v1') throw new Error('unreachable');
    expect(built.spec.query.run_ids).toBeNull();
  });

  it('refuses a truncated or partial cohort by name', () => {
    const { refusals } = resultsEvidenceDraft({
      experimentId: matrix.experiment_id,
      matrix: { ...matrix, cohort_complete: false, over_capacity: true },
      title: 'Artifact study responses',
    });
    expect(refusals).toHaveLength(2);
    expect(refusals[0]).toContain('does not carry the whole resolved cohort');
    expect(refusals[1]).toContain('exceeded the prepared-matrix capacity');
  });
});
