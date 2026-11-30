// @vitest-environment happy-dom

import { beforeEach, expect, it, vi } from 'vitest';
import { jsonResponse as json } from '@/__tests__/json-response';
import {
  boardIds,
  chartMaterialization,
  narrativeMaterialization,
  versionedBoard,
} from '@/features/boards/__tests__/board-test-fixtures';
import { publishReceipt, reportDetail } from '@/features/reports/__tests__/report-test-fixtures';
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
  const result = await reportsAPI.get(detail.publication.id, { workspaceId: WORKSPACE });
  expect(result.data.manifest.title).toBe('Titer study, edition 1');
  expect(result.data.manifest.items.map((item) => item.kind)).toEqual([
    'timeseries:v1',
    'response_table:v1',
    'kpi:v1',
    'markdown:v1',
  ]);
  expect(result.etag).toBe('"report_publication:fccca732-d9f2-5c76-9e41-a331458feecb:1"');
  expect(new Headers(vi.mocked(fetch).mock.calls[0][1]?.headers).get('X-Workspace-ID')).toBe(
    WORKSPACE
  );
  vi.mocked(fetch).mockResolvedValue(json(detail));
  await expect(reportsAPI.get(detail.publication.id)).rejects.toBeInstanceOf(ValidationError);
});
it('reads historical defaults from the frozen manifest', async () => {
  const detail = reportDetail();
  Reflect.deleteProperty(detail.manifest, 'mode');
  Reflect.deleteProperty(detail.manifest.items[0].layout, 'width');
  vi.mocked(fetch).mockResolvedValue(
    json(detail, { headers: { ETag: `"report_publication:${detail.publication.id}:1"` } })
  );

  const { data } = await reportsAPI.get(detail.publication.id);

  expect(data.manifest.mode).toBe('document');
  expect(data.manifest.items[0].layout.width).toBe('full');
});

it('rejects an invalid frozen manifest with the exact edition ETag', async () => {
  const detail = reportDetail();
  vi.mocked(fetch).mockResolvedValue(
    json(
      { ...detail, manifest: { manifest_kind: 'publication:v1' } },
      {
        headers: { ETag: `"report_publication:${detail.publication.id}:1"` },
      }
    )
  );
  await expect(reportsAPI.get(detail.publication.id)).rejects.toMatchObject({
    message: 'Response validation failed',
  });
});

it('retries a malformed frozen manifest before checking the edition ETag', async () => {
  const detail = reportDetail();
  vi.mocked(fetch)
    .mockResolvedValueOnce(json({ ...detail, manifest: { manifest_kind: 'publication:v1' } }))
    .mockResolvedValueOnce(
      json(detail, { headers: { ETag: `"report_publication:${detail.publication.id}:1"` } })
    );
  const shouldRetry = vi.fn(
    (error: unknown, attempt: number) =>
      error instanceof ValidationError &&
      error.message === 'Response validation failed' &&
      attempt === 1
  );

  const result = await reportsAPI.get(detail.publication.id, {
    retry: { times: 2, delay: 0, shouldRetry },
  });

  expect(fetch).toHaveBeenCalledTimes(2);
  expect(shouldRetry).toHaveBeenCalledWith(expect.any(ValidationError), 1);
  expect(result.data.manifest.title).toBe('Titer study, edition 1');
});

it('sends board If-Match, the shared key and exact request body, and rejects unacknowledged requests before sending', async () => {
  const board = versionedBoard();
  const request = publicationRequest(board.data, [
    chartMaterialization(),
    narrativeMaterialization(),
  ]);
  vi.mocked(fetch).mockResolvedValue(json(publishReceipt()));
  await reportsAPI.publish(boardIds.board, request, 'ui-publish', board.etag);
  expect(JSON.parse(vi.mocked(fetch).mock.lastCall![1]!.body as string)).toEqual({
    title: 'Strain review',
    mode: 'document',
    items: [
      {
        item_key: 'comparison',
        artifact_id: 'ea55f98a-6f22-424d-b224-df6ed205cf3b',
        version_id: '6193f494-a1d5-4237-8812-48aaee245ca7',
        materialization_id: '65233dd0-dc78-4c75-80c9-ea700a55d59c',
        caption: 'Treatment against control.',
        layout: { width: 'full', page_break_before: false },
        citations: [],
      },
      {
        item_key: 'narrative',
        artifact_id: 'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
        version_id: 'd1d1d1d1-d1d1-4d1d-8d1d-d1d1d1d1d1d1',
        materialization_id: 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee',
        caption: null,
        layout: { width: 'full', page_break_before: false },
        citations: [
          {
            evidence_item_key: 'comparison',
            materialization_id: '65233dd0-dc78-4c75-80c9-ea700a55d59c',
          },
        ],
      },
    ],
    acknowledgements: { narrative: true, sources_and_quality: true, warnings: true, pins: true },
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
