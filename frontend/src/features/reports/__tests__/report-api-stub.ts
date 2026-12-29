import { inTurn, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { versionRead } from '@/__tests__/fixtures/artifact-test-fixtures';
import {
  boardDetail,
  boardIds,
  chartMaterialization,
  narrativeMaterialization,
  versionedBoard,
} from '@/__tests__/fixtures/board-test-fixtures';
import { jsonResponse } from '@/__tests__/json-response';
import { sessionCapabilities } from '@/__tests__/session-capabilities-fixture';
import type {
  ArtifactMaterializationRead,
  ArtifactVersionRead,
} from '@/lib/api/endpoints/artifacts';
import type { BoardDetail } from '@/lib/api/endpoints/boards';
import type { ReportPublishRequest } from '@/lib/validation/reports.schema';
import { publishReceipt } from './report-test-fixtures';

export const BOARD = '/api/boards/{board_id}';
export const PUBLISH = '/api/boards/{board_id}/publish';
export const VERSIONS = '/api/artifacts/{artifact_id}/versions';

export const unavailable = () => new Response(null, { status: 503 });

export function versioned({ data, etag }: { data: unknown; etag: string }): Response {
  return jsonResponse(data, { headers: { ETag: etag } });
}

export function versionPage(items: ArtifactVersionRead[], next: string | null = null) {
  return { schema_version: 1 as const, items, next_cursor: next };
}

/** A publishable board in a workspace whose signed-in user may publish it. */
export function stubPublicationApi() {
  const api = stubApiFetch();

  function serveReportOperations(...operations: ('reports.publish' | 'reports.read')[]) {
    api.on(
      'get',
      '/api/capabilities',
      sessionCapabilities({
        workspaceId: 'w',
        capabilities: { reports: { enabled: true, operations } },
      })
    );
  }
  /** Answers board reads with each arrangement in turn, then repeats the last. */
  function serveBoard(first: BoardDetail, ...later: BoardDetail[]) {
    const reply = (detail: BoardDetail) => versioned(versionedBoard(detail));
    api.on('get', BOARD, inTurn(reply(first), ...later.map(reply)));
  }
  function serveEvidence(...saved: ArtifactMaterializationRead[]) {
    api.on(
      'get',
      '/api/artifact-materializations/{materialization_id}',
      ({ pathParams }) =>
        saved.find(({ id }) => id === pathParams.materialization_id) ??
        refusal(404, { code: 'not_found' })
    );
  }
  /** Every publish command sent, in order. */
  function publications() {
    return api.requestsTo('post', PUBLISH).map(({ path, body, headers }) => ({
      path,
      body: body as ReportPublishRequest,
      key: headers.get('Idempotency-Key'),
      etag: headers.get('If-Match'),
    }));
  }

  serveReportOperations('reports.publish', 'reports.read');
  serveBoard(boardDetail());
  serveEvidence(chartMaterialization(), narrativeMaterialization());
  api.on(
    'get',
    VERSIONS,
    versionPage([
      versionRead({ id: boardIds.narrativeVersion, artifact_id: boardIds.narrativeArtifact }),
    ])
  );
  api.on('post', PUBLISH, publishReceipt());
  return { ...api, serveReportOperations, serveBoard, serveEvidence, publications };
}
