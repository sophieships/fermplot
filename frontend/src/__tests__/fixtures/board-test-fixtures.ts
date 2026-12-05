import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { artifactFixture } from '@/__tests__/artifact-fixtures';
import { freshness, materializationRead } from '@/__tests__/fixtures/artifact-test-fixtures';
import type { ArtifactMaterializationRead } from '@/lib/api/endpoints/artifacts';
import type {
  BoardDetail,
  BoardItemRead,
  BoardRead,
  BoardReceipt,
  TemplatePreviewRead,
  TemplateRead,
} from '@/lib/api/endpoints/boards';

/**
 * The chart artifact and materialization are the ones the shared `markdown-v1` payload
 * fixture cites, so a narrative placed here pins exactly what the backend suite pins.
 */
export const boardIds = {
  board: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
  chartArtifact: 'ea55f98a-6f22-424d-b224-df6ed205cf3b',
  chartVersion: '6193f494-a1d5-4237-8812-48aaee245ca7',
  chart: '65233dd0-dc78-4c75-80c9-ea700a55d59c',
  refreshedChart: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc',
  narrativeArtifact: 'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
  narrativeVersion: 'd1d1d1d1-d1d1-4d1d-8d1d-d1d1d1d1d1d1',
  narrative: 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee',
  rewrittenNarrative: 'ffffffff-ffff-4fff-8fff-ffffffffffff',
  foreignArtifact: 'aaaa1111-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
  kpiArtifact: 'abababab-abab-4bab-8bab-abababababab',
  kpi: 'cdcdcdcd-cdcd-4dcd-8dcd-cdcdcdcdcdcd',
  principal: '66666666-6666-4666-8666-666666666666',
  receipt: '99999999-9999-4999-8999-999999999999',
};

const HASH = '22cbe48e68807a9cf24c1cd116d5f721e4e3f75ba0b956542c2f687e6a852535';

const attribution = {
  principal_id: boardIds.principal,
  principal_type: 'user' as const,
  actor_name: 'Sophie',
  credential_kind: 'session' as const,
};

export function chartItem(overrides: Partial<BoardItemRead> = {}): BoardItemRead {
  return {
    id: '10000000-0000-4000-8000-000000000001',
    item_key: 'comparison',
    position: 1,
    artifact_id: boardIds.chartArtifact,
    kind: 'timeseries:v1',
    title: 'Synthetic titer',
    binding: 'current',
    materialization_id: boardIds.chart,
    pinned_version_id: null,
    caption: 'Treatment against control.',
    layout: { column_span: 6, row_span: 1 },
    origin: 'manual',
    template: null,
    author: attribution,
    authorship: 'human',
    freshness: freshness(),
    citations: [],
    created_at: '2026-09-05T00:00:00Z',
    ...overrides,
  };
}

export function narrativeItem(overrides: Partial<BoardItemRead> = {}): BoardItemRead {
  return {
    id: '10000000-0000-4000-8000-000000000002',
    item_key: 'narrative',
    position: 2,
    artifact_id: boardIds.narrativeArtifact,
    kind: 'markdown:v1',
    title: 'Interpretation',
    binding: 'current',
    materialization_id: boardIds.narrative,
    pinned_version_id: null,
    caption: null,
    layout: { column_span: 6, row_span: 1 },
    origin: 'manual',
    template: null,
    author: attribution,
    authorship: 'human',
    freshness: freshness(),
    citations: [
      {
        evidence_item_key: 'comparison',
        artifact_id: boardIds.chartArtifact,
        version_id: boardIds.chartVersion,
        materialization_id: boardIds.chart,
        payload_hash: HASH,
        state: 'current',
      },
    ],
    created_at: '2026-09-05T00:00:00Z',
    ...overrides,
  };
}

export function kpiItem(overrides: Partial<BoardItemRead> = {}): BoardItemRead {
  return chartItem({
    id: '10000000-0000-4000-8000-000000000003',
    item_key: 'indicator',
    artifact_id: boardIds.kpiArtifact,
    kind: 'kpi:v1',
    title: 'Mean titer',
    materialization_id: boardIds.kpi,
    caption: null,
    layout: { column_span: 4, row_span: 1 },
    ...overrides,
  });
}

export function boardRead(overrides: Partial<BoardRead> = {}): BoardRead {
  return {
    id: boardIds.board,
    title: 'Strain review',
    mode: 'document',
    state: 'active',
    record_revision: 4,
    item_count: 2,
    template: null,
    template_bindings: null,
    creator: attribution,
    authorship: 'human',
    created_at: '2026-09-05T00:00:00Z',
    archived_at: null,
    ...overrides,
  };
}

export function boardDetail(
  items: BoardItemRead[] = [chartItem(), narrativeItem()],
  board: Partial<BoardRead> = {}
): BoardDetail {
  return {
    schema_version: 1,
    board: boardRead({ item_count: items.length, ...board }),
    items,
  };
}

export function versionedBoard(detail: BoardDetail = boardDetail()) {
  return { data: detail, etag: `"board:${detail.board.id}:${detail.board.record_revision}"` };
}

export function boardPage(items: BoardRead[], next: string | null = null) {
  return { schema_version: 1 as const, items, next_cursor: next };
}

export function boardReceipt(overrides: Partial<BoardReceipt> = {}): BoardReceipt {
  return {
    receipt_id: boardIds.receipt,
    operation: 'boards.update',
    idempotency_key: 'ui-key',
    status_code: 200,
    committed_at: '2026-09-06T00:00:00Z',
    result: { kind: 'board', id: boardIds.board, record_revision: '5' },
    ...overrides,
  };
}

export function chartMaterialization(
  overrides: Partial<ArtifactMaterializationRead> = {}
): ArtifactMaterializationRead {
  return materializationRead({
    id: boardIds.chart,
    artifact_id: boardIds.chartArtifact,
    version_id: boardIds.chartVersion,
    ...overrides,
  });
}

/** The shared `kpi-v1` payload with contributors named and valued like alpha's runs. */
export function kpiMaterialization(
  contributors: { run_label: string; value: number; block_label: string }[] = [
    { run_label: 'KOM510-OPT03-U01', value: 12.34, block_label: 'Week 1' },
    { run_label: 'KOM510-OPT03-U02', value: 567.8, block_label: 'Week 2' },
  ]
): ArtifactMaterializationRead {
  const payload = artifactFixture('kpi-v1') as Record<string, unknown> & {
    contributors: Record<string, unknown>[];
  };
  return materializationRead({
    id: boardIds.kpi,
    artifact_id: boardIds.kpiArtifact,
    payload: {
      ...payload,
      all_blocks: true,
      value: contributors.reduce((sum, item) => sum + item.value, 0) / contributors.length,
      contributors: payload.contributors.map((contributor, index) => ({
        ...contributor,
        ...contributors[index],
      })),
    },
  });
}

/** The saved narrative, whose payload freezes exactly the citations the board records. */
export function narrativeMaterialization(
  citedMaterializationId: string = boardIds.chart,
  overrides: Partial<ArtifactMaterializationRead> = {}
): ArtifactMaterializationRead {
  const payload = artifactFixture('markdown-v1') as Record<string, unknown> & {
    blocks: unknown[];
    citations: { materialization_id: string }[];
  };
  return materializationRead({
    id: boardIds.narrative,
    artifact_id: boardIds.narrativeArtifact,
    version_id: boardIds.narrativeVersion,
    payload: {
      ...payload,
      citations: payload.citations.map((citation) => ({
        ...citation,
        materialization_id: citedMaterializationId,
      })),
    },
    ...overrides,
  });
}

const TEMPLATE_HASH = 'b'.repeat(64);

export function runComparisonTemplate(overrides: Partial<TemplateRead> = {}): TemplateRead {
  return {
    key: 'run-comparison:v1',
    version: 1,
    hash: TEMPLATE_HASH,
    title: 'Run comparison with interpretation',
    description: 'One chart comparing the selected runs, with a narrative written against it.',
    mode: 'document',
    slots: [
      { name: 'run_ids', slot_type: 'run_ids', required: true, minimum: 2, maximum: 12 },
      { name: 'metric_id', slot_type: 'metric_id', required: true, minimum: null, maximum: null },
      {
        name: 'acquisition_ids',
        slot_type: 'acquisition_ids',
        required: false,
        minimum: null,
        maximum: null,
      },
      { name: 'title', slot_type: 'title', required: true, minimum: null, maximum: null },
      { name: 'narrative', slot_type: 'text', required: true, minimum: null, maximum: null },
    ],
    items: [
      {
        item_key: 'comparison',
        kind: 'timeseries:v1',
        position: 1,
        title: 'Run comparison',
        cites: [],
      },
      {
        item_key: 'narrative',
        kind: 'markdown:v1',
        position: 2,
        title: 'Interpretation',
        cites: ['comparison'],
      },
    ],
    ...overrides,
  };
}

export function studyResponseTemplate(): TemplateRead {
  return {
    key: 'study-response-review:v3',
    version: 3,
    hash: TEMPLATE_HASH,
    title: 'Study response table with indicator',
    description: 'The prepared response table and one indicator across the selected cohort.',
    mode: 'document',
    slots: [
      {
        name: 'experiment_id',
        slot_type: 'experiment_id',
        required: true,
        minimum: null,
        maximum: null,
      },
      { name: 'run_ids', slot_type: 'run_ids', required: false, minimum: 1, maximum: 500 },
      {
        name: 'response_id',
        slot_type: 'response_id',
        required: true,
        minimum: null,
        maximum: null,
      },
      { name: 'title', slot_type: 'title', required: true, minimum: null, maximum: null },
      { name: 'narrative', slot_type: 'text', required: true, minimum: null, maximum: null },
    ],
    items: [
      {
        item_key: 'response_table',
        kind: 'response_table:v1',
        position: 1,
        title: 'Response table',
        cites: [],
      },
      {
        item_key: 'indicator',
        kind: 'kpi:v1',
        position: 2,
        title: 'Mean of the selected response',
        cites: [],
      },
      {
        item_key: 'narrative',
        kind: 'markdown:v1',
        position: 3,
        title: 'Interpretation',
        cites: ['response_table', 'indicator'],
      },
    ],
  };
}

export function templatePreview(): TemplatePreviewRead {
  return {
    schema_version: 1 as const,
    key: 'run-comparison:v1',
    version: 1,
    hash: TEMPLATE_HASH,
    mode: 'document' as const,
    items: [
      {
        item_key: 'comparison',
        kind: 'timeseries:v1' as const,
        title: 'Aeration study: comparison',
        payload: artifactFixture('timeseries-v1') as Record<string, unknown>,
        payload_bytes: 6783,
        definition_hash: HASH,
        input_vector_hash: HASH,
        warnings: [],
        cites: [],
      },
      {
        item_key: 'narrative',
        kind: 'markdown:v1' as const,
        title: 'Aeration study: interpretation',
        payload: null,
        payload_bytes: 264,
        definition_hash: null,
        input_vector_hash: null,
        warnings: [],
        cites: ['comparison'],
      },
    ],
    total_payload_bytes: 7047,
    total_retained_points: 6,
    total_discovered_series: 2,
    renderer_profile: 'interactive-v1',
    renderer_build: 'artifact-payload-1',
    captured_at: '2026-09-06T00:00:00Z',
  };
}

export async function pickMetric() {
  await userEvent.click(await screen.findByRole('button', { name: /^Metric/ }));
  await userEvent.click(await screen.findByRole('option', { name: /^Titer/ }));
}

export async function completeBinding() {
  await userEvent.click(await screen.findByRole('checkbox', { name: 'Fed-batch 12' }));
  await userEvent.click(screen.getByRole('checkbox', { name: 'Fed-batch 13' }));
  await pickMetric();
  await userEvent.type(screen.getByRole('textbox', { name: /^Board title/ }), 'Aeration study');
  await userEvent.type(
    screen.getByRole('textbox', { name: /^Narrative/ }),
    'The treated runs ran higher.'
  );
}
