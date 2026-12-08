import { within } from '@testing-library/react';
import type userEvent from '@testing-library/user-event';
import { artifactFixture } from '@/__tests__/artifact-fixtures';
import { chooseOption } from '@/__tests__/select-option';
import type {
  ArtifactDependencyRead,
  ArtifactDetail,
  ArtifactFreshness,
  ArtifactKindsRead,
  ArtifactMaterializationRead,
  ArtifactPage,
  ArtifactPreviewRead,
  ArtifactRead,
  ArtifactReceipt,
  ArtifactRequestRead,
  ArtifactVersionRead,
} from '@/lib/api/endpoints/artifacts';

export const ids = {
  artifact: '11111111-1111-4111-8111-111111111111',
  version: '22222222-2222-4222-8222-222222222222',
  materialization: '33333333-3333-4333-8333-333333333333',
  manifest: '44444444-4444-4444-8444-444444444444',
  request: '55555555-5555-4555-8555-555555555555',
  principal: '66666666-6666-4666-8666-666666666666',
  run: '64810e7e-e135-4bac-88bb-76d9e68a1663',
  experiment: '7f2bcdaa-787f-49f6-8a05-9d44dd3f7699',
  response: '0e7c0c0b-d266-4b06-829d-9607ec6c5481',
};

const HASH = 'a'.repeat(64);

export function freshness(overrides: Partial<ArtifactFreshness> = {}): ArtifactFreshness {
  return {
    data_state: 'fresh',
    definition_state: 'current',
    render_state: 'supported',
    reasons: [],
    ...overrides,
  };
}

const attribution = {
  principal_id: ids.principal,
  principal_type: 'user' as const,
  actor_name: 'Sophie',
  credential_kind: 'session' as const,
};

export function artifactRead(overrides: Partial<ArtifactRead> = {}): ArtifactRead {
  return {
    id: ids.artifact,
    kind: 'timeseries:v1',
    title: 'Synthetic titer',
    state: 'active',
    record_revision: 3,
    version_count: 2,
    head_version_id: ids.version,
    head_materialization_id: ids.materialization,
    creator: attribution,
    created_at: '2026-09-01T00:00:00Z',
    archived_at: null,
    freshness: freshness(),
    scope: { run_count: 1, metric_count: null, response_count: null, citation_count: null },
    ...overrides,
  };
}

export function versionRead(overrides: Partial<ArtifactVersionRead> = {}): ArtifactVersionRead {
  return {
    id: ids.version,
    artifact_id: ids.artifact,
    kind: 'timeseries:v1',
    version_number: 2,
    title: 'Synthetic titer',
    definition_hash: HASH,
    spec: {
      kind: 'timeseries:v1',
      schema_version: 1,
      title: 'Synthetic titer',
      query: {
        kind: 'series',
        series_representation: 'acquisition-v1',
        run_ids: [ids.run],
        metric_ids: null,
        acquisition_ids: null,
        alignment: 'relative',
        event_anchor: null,
        phase_filter: null,
        start_hours: null,
        end_hours: null,
        quality: ['good', 'suspect'],
        point_budget: 1000,
        include_events: false,
        include_phases: false,
      },
    },
    author: attribution,
    created_at: '2026-09-02T00:00:00Z',
    ...overrides,
  };
}

export function artifactDependency(
  edge: Pick<ArtifactDependencyRead, 'edge_kind'> & Partial<ArtifactDependencyRead>
): ArtifactDependencyRead {
  return {
    acquisition_id: null,
    capture_id: null,
    analysis_result_id: null,
    analysis_run_id: null,
    catalogue_epoch: null,
    context_revision: null,
    data_revision: null,
    data_source_id: null,
    digest: null,
    experiment_id: null,
    materialization_id: null,
    response_id: null,
    run_id: null,
    scientific_input_manifest_id: null,
    source_sha256: null,
    spec_version_id: null,
    ...edge,
  };
}

export function materializationRead(
  overrides: Partial<ArtifactMaterializationRead> = {}
): ArtifactMaterializationRead {
  return {
    id: ids.materialization,
    artifact_id: ids.artifact,
    version_id: ids.version,
    payload: artifactFixture('timeseries-v1') as Record<string, unknown>,
    payload_bytes: 6783,
    payload_hash: HASH,
    presentation_hash: HASH,
    input_vector_hash: HASH,
    warnings: [],
    renderer_profile: 'interactive-v1',
    renderer_build: 'artifact-payload-1',
    captured_at: '2026-09-02T00:00:00Z',
    created_at: '2026-09-02T00:00:00Z',
    input_manifest: {
      id: ids.manifest,
      manifest_kind: 'series_selection:v1',
      schema_version: 1,
      root_sha256: HASH,
      selection: {},
      catalog_fingerprint: HASH,
      catalogue_epoch: 45,
      discovered_series_count: 2,
      original_point_count: 6,
      retained_point_count: 6,
      reduction_algorithm: 'minmax',
      reduction_version: 1,
      dependencies: [
        artifactDependency({
          edge_kind: 'run',
          run_id: ids.run,
          data_revision: 0,
        }),
      ],
    },
    freshness: freshness(),
    ...overrides,
  };
}

export function detail(overrides: Partial<ArtifactDetail> = {}): ArtifactDetail {
  return {
    schema_version: 1,
    artifact: artifactRead(),
    head_version: versionRead(),
    head_materialization: materializationRead(),
    ...overrides,
  };
}

export function versionedDetail(overrides: Partial<ArtifactDetail> = {}) {
  const data = detail(overrides);
  return { data, etag: `"artifact:${data.artifact.id}:${data.artifact.record_revision}"` };
}

export function requestRead(overrides: Partial<ArtifactRequestRead> = {}): ArtifactRequestRead {
  return {
    id: ids.request,
    artifact_id: ids.artifact,
    target_version_id: ids.version,
    kind: 'timeseries:v1',
    state: 'running',
    failure_code: null,
    attempt_count: 1,
    materialization_id: null,
    control_revision: 2,
    etag: `"artifact_request:${ids.request}:2"`,
    cancel_requested_at: null,
    created_at: '2026-09-02T00:00:00Z',
    finished_at: null,
    ...overrides,
  };
}

/** The kind catalogue as `GET /api/artifact-kinds` publishes it: narrative is inline only. */
export function kindsRead(): ArtifactKindsRead {
  return {
    schema_version: 1,
    kinds: (
      [
        ['timeseries:v1', 'Time series', true],
        ['response_table:v1', 'Response table', true],
        ['kpi:v1', 'Key performance indicator', true],
        ['markdown:v1', 'Narrative', false],
        ['effects:v1', 'Effects', false],
      ] as const
    ).map(([kind, title, asynchronous]) => ({
      kind,
      title,
      spec_schema_version: 1 as const,
      payload_schema_version: 1 as const,
      renderer_profile: 'interactive-v1',
      renderer_build: 'artifact-payload-1',
      supports_async_preparation: asynchronous,
      spec_schema: {},
      payload_schema: {},
    })),
  };
}

export function page(items: ArtifactRead[], next: string | null = null): ArtifactPage {
  return { schema_version: 1 as const, items, next_cursor: next };
}

export function createReceipt(kind: ArtifactReceipt['result']['kind']): ArtifactReceipt {
  return {
    receipt_id: ids.manifest,
    operation: 'artifacts.create',
    idempotency_key: 'k',
    status_code: kind === 'artifact' ? 201 : 202,
    committed_at: '2026-09-02T00:00:00Z',
    result: { kind, id: kind === 'artifact' ? ids.artifact : ids.request, record_revision: '1' },
  };
}

export async function saveInBackground(
  user: ReturnType<typeof userEvent.setup>,
  scope: HTMLElement
) {
  await chooseOption(
    within(scope).getByLabelText('Preparation'),
    'Prepare in the background',
    user
  );
  await user.click(within(scope).getByRole('button', { name: 'Save artifact' }));
}

export function previewRead(payload: unknown): ArtifactPreviewRead {
  return {
    schema_version: 1 as const,
    kind: 'timeseries:v1' as const,
    definition_hash: 'b'.repeat(64),
    input_vector_hash: 'c'.repeat(64),
    payload: payload as Record<string, unknown>,
    payload_bytes: 6783,
    warnings: [],
    renderer_profile: 'interactive-v1',
    renderer_build: 'artifact-payload-1',
    captured_at: '2026-09-02T00:00:00Z',
  };
}
