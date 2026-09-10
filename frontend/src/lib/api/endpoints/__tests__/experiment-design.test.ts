// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { readConditionMatrix } from '@/features/experiments/hooks/use-design-pages';
import { readDestinationContext } from '@/features/upload/hooks/use-destination-context';
import { experimentDesignAPI } from '../experiment-design';

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'person:workspace' }),
}));

global.fetch = vi.fn();

Object.defineProperty(window, 'location', {
  value: { origin: 'http://localhost:3100' },
  writable: true,
});

const experimentId = 'ffffffff-1111-4222-8333-444444444444';
const factorId = 'eeeeeeee-1111-4222-8333-444444444444';
const unitId = 'dddddddd-1111-4222-8333-444444444444';
const conditionId = 'cccccccc-1111-4222-8333-444444444444';
const strongEtag = `"experiment:${experimentId}:3"`;
// What nginx sends once its gzip filter has compressed the body (docker/nginx).
const weakEtag = `W/${strongEtag}`;

const factorPage = {
  total: 1,
  limit: 20,
  offset: 0,
  factors: [
    {
      id: factorId,
      name: 'Probe condition',
      kind: 'categorical',
      position: 1,
      retired_at: null,
      active_version: {
        id: factorId,
        version: 1,
        name: 'Probe condition',
        kind: 'categorical',
        unit_id: null,
        dimensionless: true,
        levels: ['clean', 'do_probe_spike'],
      },
    },
  ],
};
const unitPage = {
  total: 1,
  limit: 1,
  offset: 0,
  units: [
    {
      id: unitId,
      current_run_id: null,
      label: 'Control - clean probe',
      position: 1,
      sample_role: 'control',
      design_role: 'unspecified',
      replicate_kind: 'unspecified',
      block_label: null,
      replicate_group: null,
      placement: null,
      note: null,
      retired_at: null,
    },
  ],
};
const conditionPage = {
  total: 1,
  limit: 2,
  offset: 0,
  assignments: [
    {
      id: conditionId,
      unit_id: unitId,
      factor_id: factorId,
      kind: 'planned',
      value_numeric: null,
      value_categorical: 'clean',
      provenance: null,
      reason: null,
      actor: 'Developer',
      actor_principal_id: null,
      created_at: '2026-09-06T00:00:00Z',
      factor_version: factorPage.factors[0].active_version,
    },
  ],
};
const experiment = {
  id: experimentId,
  name: 'Browser acceptance glucose study',
  description: null,
  status: 'active',
  run_count: 2,
  created_at: '2026-09-06T00:00:00Z',
  updated_at: '2026-09-06T00:00:00Z',
  objective: null,
  experiment_type: 'comparison',
  program: null,
  legacy_status: null,
  owner_membership_id: null,
  predecessor_id: null,
  record_revision: '3',
  context_revision: '3',
  planned_unit_count: 4,
  bound_unit_count: 2,
  started_at: null,
  completed_at: null,
  archived_at: null,
  archived_from_status: null,
  owner: null,
  predecessor: null,
};
const receipt = {
  receipt_id: 'bbbbbbbb-1111-4222-8333-444444444444',
  operation: 'experiment.conditions.edit',
  idempotency_key: 'ui-key',
  status_code: 200,
  committed_at: '2026-09-06T00:00:01Z',
  result: {
    kind: 'experiment',
    id: experimentId,
    record_revision: '4',
    context_revision: '4',
  },
};

function json(body: unknown, etag?: string): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'Content-Type': 'application/json', ...(etag ? { ETag: etag } : {}) },
  });
}

describe('design reads behind a compressing proxy', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockFetch.mockReset();
    mockFetch.mockImplementation(async (url: string) => {
      if (url.includes('/factors')) return json(factorPage, weakEtag);
      if (url.includes('/design-units')) return json(unitPage, weakEtag);
      if (url.includes('/conditions')) return json(conditionPage, weakEtag);
      if (url.endsWith(`/experiments/${experimentId}`)) return json(experiment);
      throw new Error(`unexpected request ${url}`);
    });
  });

  it('reads a versioned page whose ETag was weakened and keeps the strong revision tag', async () => {
    const page = await experimentDesignAPI.units(experimentId, { limit: 1 });

    expect(page.etag).toBe(strongEtag);
    expect(page.data.units.map((unit) => unit.id)).toEqual([unitId]);
  });

  it('sends the strong tag back in If-Match, which the server compares exactly', async () => {
    const page = await experimentDesignAPI.factors(experimentId);
    mockFetch.mockResolvedValueOnce(json(receipt));

    await experimentDesignAPI.save(
      experimentId,
      'conditions',
      {
        assignments: [
          { unit_id: unitId, factor_id: factorId, kind: 'recorded', value_categorical: 'clean' },
        ],
      },
      'ui-key',
      page.etag
    );

    const request = mockFetch.mock.calls.at(-1)?.[1] as RequestInit;
    expect(new Headers(request.headers).get('If-Match')).toBe(strongEtag);
  });

  it('assembles the condition matrix when every page arrives with a weak tag', async () => {
    const factors = await experimentDesignAPI.factors(experimentId);

    const matrix = await readConditionMatrix(
      experimentId,
      unitId,
      factors,
      new AbortController().signal
    );

    expect(matrix.etag).toBe(strongEtag);
    expect(matrix.data.assignments.map((row) => row.id)).toEqual([conditionId]);
  });

  it('resolves the upload destination when the unit page arrives with a weak tag', async () => {
    const context = await readDestinationContext(
      experimentId,
      unitId,
      new AbortController().signal
    );

    expect(context.etag).toBe(strongEtag);
    expect(context.unit.id).toBe(unitId);
  });
});
