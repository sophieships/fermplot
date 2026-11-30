import { afterEach, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import { requestUrl } from '@/__tests__/request-url';
import {
  detail,
  ids,
  materializationRead,
} from '@/features/artifacts/__tests__/artifact-test-fixtures';
import { APIError, ValidationError } from '../../errors';
import { artifactsAPI } from '../artifacts';

afterEach(() => vi.unstubAllGlobals());

it('retries a keyed refresh with the same workspace and precondition and returns the final refusal', async () => {
  const fetch = vi
    .fn<typeof globalThis.fetch>()
    .mockResolvedValueOnce(new Response('Unavailable', { status: 503 }))
    .mockResolvedValueOnce(
      jsonResponse(
        { detail: { code: 'precondition_failed' } },
        { status: 412, statusText: 'Precondition Failed' }
      )
    );
  vi.stubGlobal('fetch', fetch);

  const result = artifactsAPI.refresh(
    ids.artifact,
    'inline',
    'refresh-key',
    '"artifact:11111111-1111-4111-8111-111111111111:3"',
    { workspaceId: 'workspace-7', retry: { times: 2, delay: 0 } }
  );

  await expect(result).rejects.toBeInstanceOf(APIError);
  await expect(result).rejects.toMatchObject({
    message: 'API Error: 412 Precondition Failed',
    body: { detail: { code: 'precondition_failed' } },
  });
  expect(fetch).toHaveBeenCalledTimes(2);
  for (const [url, init] of fetch.mock.calls) {
    const headers = new Headers(init?.headers);
    expect(requestUrl(url).path).toBe(
      '/api/artifacts/11111111-1111-4111-8111-111111111111/refresh'
    );
    expect(init?.method).toBe('POST');
    expect(init?.body).toBe('{"preparation":"inline"}');
    expect(headers.get('Content-Type')).toBe('application/json');
    expect(headers.get('Idempotency-Key')).toBe('refresh-key');
    expect(headers.get('If-Match')).toBe('"artifact:11111111-1111-4111-8111-111111111111:3"');
    expect(headers.get('X-Workspace-ID')).toBe('workspace-7');
  }
});

it('requires a 64-character lowercase hexadecimal dependency checksum', async () => {
  const materialization = materializationRead();
  materialization.input_manifest.dependencies[0].source_sha256 = 'NOT-A-CHECKSUM';
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(materialization)));

  const response = artifactsAPI.materialization(ids.materialization);

  await expect(response).rejects.toBeInstanceOf(ValidationError);
  await expect(response).rejects.toMatchObject({
    message: 'Response validation failed',
    errors: { issues: [{ path: ['input_manifest', 'dependencies', 0, 'source_sha256'] }] },
  });
});

it('requires a hexadecimal manifest catalog fingerprint before checking the detail revision', async () => {
  const materialization = materializationRead();
  materialization.input_manifest.catalog_fingerprint = 'bad-fingerprint';
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue(jsonResponse(detail({ head_materialization: materialization })))
  );

  const response = artifactsAPI.get(ids.artifact);

  await expect(response).rejects.toBeInstanceOf(ValidationError);
  await expect(response).rejects.toMatchObject({
    message: 'Response validation failed',
    errors: {
      issues: [{ path: ['head_materialization', 'input_manifest', 'catalog_fingerprint'] }],
    },
  });
});

it('retries a materialization whose stored warning lacks a message', async () => {
  const materialization = materializationRead();
  const fetch = vi
    .fn<typeof globalThis.fetch>()
    .mockResolvedValueOnce(
      jsonResponse({ ...materialization, warnings: [{ code: 'sparse_data' }] })
    )
    .mockResolvedValueOnce(
      jsonResponse({
        ...materialization,
        warnings: [{ code: 'sparse_data', message: 'Only two points remain.' }],
      })
    );
  vi.stubGlobal('fetch', fetch);

  const result = await artifactsAPI.materialization(ids.materialization, {
    retry: {
      times: 2,
      delay: 0,
      shouldRetry: (error, attempt) => error instanceof ValidationError && attempt < 2,
    },
  });

  expect(fetch).toHaveBeenCalledTimes(2);
  expect(result.warnings[0].message).toBe('Only two points remain.');
});
