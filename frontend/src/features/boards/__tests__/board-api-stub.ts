import { inTurn, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { page } from '@/__tests__/fixtures/artifact-test-fixtures';
import {
  boardDetail,
  boardReceipt,
  chartItem,
  chartMaterialization,
  narrativeMaterialization,
  runComparisonTemplate,
  versionedBoard,
} from '@/__tests__/fixtures/board-test-fixtures';
import { sessionCapabilities } from '@/__tests__/session-capabilities-fixture';
import {
  ARTIFACTS,
  MATERIALIZATION,
  sent,
  versioned,
} from '@/features/artifacts/__tests__/artifact-api-stub';
import type { ArtifactMaterializationRead } from '@/lib/api/endpoints/artifacts';
import type { BoardDetail, TemplateRead } from '@/lib/api/endpoints/boards';
import type { BoardDocument } from '@/lib/validation/boards.schema';

export const BOARDS = '/api/boards';
export const BOARD = '/api/boards/{board_id}';
export const ARCHIVE_BOARD = '/api/boards/{board_id}/archive';
export const TEMPLATES = '/api/templates';

export const boardReply = (detail?: BoardDetail) => versioned(versionedBoard(detail));

export function catalogue(...templates: TemplateRead[]) {
  return { schema_version: 1 as const, templates };
}

export function chartItems(count: number) {
  return Array.from({ length: count }, (_unused, index) =>
    chartItem({
      id: `10000000-0000-4000-8000-${String(index).padStart(12, '0')}`,
      item_key: index === 0 ? 'comparison' : `chart-${index}`,
      position: index + 1,
    })
  );
}

/** A workspace with one saved board, the evidence it shows and Reports switched on. */
export function stubBoardApi() {
  const api = stubApiFetch();

  /** Answers board reads with each arrangement in turn, then repeats the last. */
  function serveBoard(first: BoardDetail, ...later: BoardDetail[]) {
    api.on('get', BOARD, inTurn(boardReply(first), ...later.map((detail) => boardReply(detail))));
  }
  function serveEvidence(...saved: ArtifactMaterializationRead[]) {
    api.on(
      'get',
      MATERIALIZATION,
      ({ pathParams }) =>
        saved.find(({ id }) => id === pathParams.materialization_id) ??
        refusal(404, { code: 'not_found' })
    );
  }
  /** Every arrangement sent to the board, in order. */
  function saves() {
    return api
      .requestsTo('put', BOARD)
      .map((request) => ({ ...sent(request), body: request.body as BoardDocument }));
  }

  api.on(
    'get',
    '/api/capabilities',
    sessionCapabilities({
      workspaceId: 'w',
      capabilities: { reports: { enabled: true, operations: ['reports.publish', 'reports.read'] } },
    })
  );
  api.on('get', ARTIFACTS, page([]));
  api.on('get', TEMPLATES, catalogue(runComparisonTemplate()));
  api.on('put', BOARD, boardReceipt());
  serveBoard(boardDetail());
  serveEvidence(chartMaterialization(), narrativeMaterialization());
  return { ...api, serveBoard, serveEvidence, saves };
}
