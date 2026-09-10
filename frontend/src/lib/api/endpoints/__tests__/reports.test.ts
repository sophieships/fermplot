// @vitest-environment happy-dom
import { beforeEach, expect, it, vi } from 'vitest';
import {
  reportDetail,
  exportRead,
  exportReceipt,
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
import { reportExportsAPI, reportsAPI } from '../reports';

global.fetch = vi.fn();
Object.defineProperty(window, 'location', {
  value: { origin: 'http://localhost:3100' },
  writable: true,
});
const WORKSPACE = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';
beforeEach(() => vi.mocked(fetch).mockReset());
function json(body: unknown, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'Content-Type': 'application/json', ...headers },
  });
}
it('validates the frozen detail and retains its exact HTTP ETag for exports', async () => {
  const detail = reportDetail();
  const etag = `"report_publication:${detail.publication.id}:1"`;
  vi.mocked(fetch).mockResolvedValue(json(detail, { ETag: etag }));
  expect(await reportsAPI.get(detail.publication.id, { workspaceId: WORKSPACE })).toEqual({
    data: detail,
    etag,
  });
  expect(vi.mocked(fetch).mock.calls[0][1]).toMatchObject({
    cache: 'no-store',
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
  expect(vi.mocked(fetch).mock.calls[0][1]).toMatchObject({
    method: 'POST',
    body: JSON.stringify(request),
  });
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
it('validates the export receipt and status, and carries workspace selection on content reads', async () => {
  const detail = reportDetail();
  const receipt = exportReceipt();
  vi.mocked(fetch)
    .mockResolvedValueOnce(json(receipt))
    .mockResolvedValueOnce(json(exportRead('queued')))
    .mockResolvedValueOnce(
      new Response('%PDF-test', {
        headers: {
          'Content-Type': 'application/pdf',
          'Content-Disposition': 'attachment; filename="edition.pdf"',
        },
      })
    );
  expect(
    await reportExportsAPI.create(
      detail.publication.id,
      { format: 'pdf', renderer_profile: 'publication-v1' },
      'ui-export',
      `"report_publication:${detail.publication.id}:1"`
    )
  ).toEqual(receipt);
  expect((await reportExportsAPI.get(receipt.result.id)).state).toBe('queued');
  const content = await reportExportsAPI.content(receipt.result.id, { workspaceId: WORKSPACE });
  expect(await content.blob.text()).toBe('%PDF-test');
  expect(content.filename).toBe('edition.pdf');
  expect(new Headers(vi.mocked(fetch).mock.calls[2][1]?.headers).get('X-Workspace-ID')).toBe(
    WORKSPACE
  );
  expect(vi.mocked(fetch).mock.calls[2][1]).toMatchObject({
    cache: 'no-store',
  });
});
