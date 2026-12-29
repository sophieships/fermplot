import { inTurn, type RecordedRequest, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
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
import { jsonResponse } from '@/__tests__/json-response';
import { sessionCapabilities } from '@/__tests__/session-capabilities-fixture';
import type { ArtifactMaterializationRead } from '@/lib/api/endpoints/artifacts';
import type { BoardDetail, TemplateRead } from '@/lib/api/endpoints/boards';
import type { BoardDocument } from '@/lib/validation/boards.schema';

export const ARTIFACTS = '/api/artifacts';
export const ARTIFACT = '/api/artifacts/{artifact_id}';
export const MATERIALIZATION = '/api/artifact-materializations/{materialization_id}';
export const BOARDS = '/api/boards';
export const BOARD = '/api/boards/{board_id}';
export const ARCHIVE_BOARD = '/api/boards/{board_id}/archive';
export const TEMPLATES = '/api/templates';

export const pending = () => new Promise<never>(() => undefined);
export const unavailable = () => new Response(null, { status: 503 });

/** Answers a read with the revision its next command must name in `If-Match`. */
export function versioned({ data, etag }: { data: unknown; etag: string }): Response {
  return jsonResponse(data, { headers: { ETag: etag } });
}

/** What a command sent: its target, body, idempotency key and revision precondition. */
export function sent({ path, body, headers }: RecordedRequest) {
  return { path, body, key: headers.get('Idempotency-Key'), etag: headers.get('If-Match') };
}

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
