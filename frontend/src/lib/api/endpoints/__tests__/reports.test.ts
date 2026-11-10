// @vitest-environment happy-dom
import { jsonResponse as json } from '@/__tests__/json-response';
import { beforeEach, expect, it, vi } from 'vitest';
import {
  reportDetail,
  publishReceipt,
} from '@/features/reports/__tests__/report-test-fixtures';
import {
  boardIds,
  chartMaterialization,
  narrativeMaterialization,
  versionedBoard,
} from '@/features/boards/__tests__/board-test-fixtures';
import { publicationRequest } from '@/features/reports/lib/publication-review';
import { UnsentRequestError, ValidationError } from '../../errors';
import { reportsAPI } from '../reports';

global.fetch = vi.fn();
Object.defineProperty(window, 'location', {
  value: { origin: 'http://localhost:3100' },
  writable: true,
});
const WORKSPACE = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';
beforeEach(() => vi.mocked(fetch).mockReset());
it('validates the frozen detail and retains its exact HTTP ETag', async () => {
  const detail = reportDetail();
  const etag = `"report_publication:${detail.publication.id}:1"`;
  vi.mocked(fetch).mockResolvedValue(json(detail, { headers: { ETag: etag } }));
  expect(await reportsAPI.get(detail.publication.id, { workspaceId: WORKSPACE })).toEqual({
    data: detail,
    etag,
  });
  expect(new Headers(vi.mocked(fetch).mock.calls[0][1]?.headers).get('X-Workspace-ID')).toBe(
    WORKSPACE
  );
  vi.mocked(fetch).mockResolvedValue(json(detail));
  await expect(reportsAPI.get(detail.publication.id)).rejects.toBeInstanceOf(ValidationError);
});
it('sends board If-Match, the shared key and exact request body, and rejects unacknowledged requests before sending', async () => {
  const board = versionedBoard();
  const request = publicationRequest(board.data, [
    chartMaterialization(),
    narrativeMaterialization(),
  ]);
  vi.mocked(fetch).mockResolvedValue(json(publishReceipt()));
  await reportsAPI.publish(boardIds.board, request, 'ui-publish', board.etag);
  expect(JSON.parse(vi.mocked(fetch).mock.lastCall![1]!.body as string)).toEqual(request);
  const headers = new Headers(vi.mocked(fetch).mock.calls[0][1]?.headers);
  expect(headers.get('If-Match')).toBe(`"board:${boardIds.board}:4"`);
  expect(headers.get('Idempotency-Key')).toBe('ui-publish');
  const invalid = structuredClone(request);
  Reflect.set(invalid.acknowledgements, 'pins', false);
  await expect(
    reportsAPI.publish(boardIds.board, invalid, 'ui-rejected', board.etag)
  ).rejects.toBeInstanceOf(UnsentRequestError);
  expect(fetch).toHaveBeenCalledTimes(1);
});
