import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  type ApiFetchStub,
  deferredReply,
  inTurn,
  type Reply,
  refusal,
} from '@/__tests__/fetch-stub';
import { testQueryWrapper } from '@/__tests__/query-client';
import { ingestionJob } from '@/lib/api/endpoints/__tests__/ingestion-fixtures';
import type {
  FileUploadAcceptedResponse,
  UploadDestinationAccepted,
} from '@/lib/api/endpoints/upload';
import { UnsentRequestError } from '@/lib/api/errors';
import { useDestinationUpload } from '../hooks/use-destination-upload';
import { plainUploadRefusal, usePlainUpload } from '../hooks/use-plain-upload';
import { useUploadIngestion } from '../hooks/use-upload-ingestion';
import {
  dropConnection,
  JOB,
  replayKey,
  settle,
  stubUploadApi,
  UPLOAD,
  uploads,
} from './upload-api';
import { plainUploadAccepted } from './upload-fixtures';

const file = new File(['a,b\n1,2'], 'data.csv', { type: 'text/csv' });

let api: ApiFetchStub;
const sentKeys = () => api.requestsTo('post', UPLOAD).map(replayKey);

beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
  api = stubUploadApi();
});

describe('usePlainUpload', () => {
  const renderPlainUpload = () => renderHook(usePlainUpload, { wrapper: testQueryWrapper() });

  it('retries an unconfirmed upload of the same file under its key', async () => {
    api.on('post', UPLOAD, inTurn<FileUploadAcceptedResponse>(dropConnection, plainUploadAccepted));
    const { result } = renderPlainUpload();

    await act(async () => {
      expect(await result.current.upload(file, 'timeseries', 'UTC')).toBeNull();
    });
    expect(result.current.error).toMatch(/^Failed to upload data\.csv: /);
    await act(async () => {
      expect(await result.current.upload(file, 'timeseries', 'UTC')).toEqual(plainUploadAccepted);
    });

    const [first, retry] = sentKeys();
    expect(retry).toBe(first);
    expect(uploads(api)[1].get('file')).toBe(file);
    expect(result.current.error).toBeNull();
  });

  it('sends a new key for a changed request or after a refusal', async () => {
    api.on(
      'post',
      UPLOAD,
      inTurn<FileUploadAcceptedResponse>(
        dropConnection,
        refusal(409, { code: 'upload_too_large' }),
        plainUploadAccepted
      )
    );
    const { result } = renderPlainUpload();

    for (const timezone of ['UTC', 'Europe/Paris', 'Europe/Paris']) {
      await act(async () => {
        await result.current.upload(file, 'timeseries', timezone);
      });
    }

    expect(new Set(sentKeys()).size).toBe(3);
  });

  it('promotes a staged file under a profile revision without resending its bytes', async () => {
    const revisionId = 'ffffffff-ffff-4fff-8fff-ffffffffffff';
    const { result } = renderPlainUpload();

    await act(async () => {
      await result.current.promote(
        file,
        'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee',
        revisionId,
        'assay',
        ''
      );
    });

    const [formData] = uploads(api);
    expect(formData.get('file')).toBeNull();
    expect(formData.get('staged_file_id')).toBe('eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee');
    expect(formData.get('source_profile_revision_id')).toBe(revisionId);
    expect(formData.has('layout_profile')).toBe(false);
    expect(formData.get('file_kind')).toBe('assay');
    expect(formData.has('timezone')).toBe(false);
  });

  it('keeps the key of an upload the page itself could not send', () => {
    const unsent = new UnsentRequestError('This body is not one the server accepts.', null);
    expect(plainUploadRefusal(unsent)).toMatchObject({ retain: true });
  });
});

describe('useDestinationUpload', () => {
  const parts = {
    file,
    fileKind: 'timeseries' as const,
    timezone: 'UTC',
    destination: {
      experiment_id: 'ffffffff-1111-4222-8333-444444444444',
      unit_id: 'eeeeeeee-1111-4222-8333-444444444444',
    },
    etag: '"experiment:ffffffff-1111-4222-8333-444444444444:3"',
  };

  const accepted: UploadDestinationAccepted = {
    receipt_id: 'aaaaaaaa-1111-4222-8333-444444444444',
    result_kind: 'ingestion_job',
    job_id: 'cccccccc-1111-4222-8333-444444444444',
    destination: parts.destination,
    expected_record_revision: '3',
    expected_context_revision: '3',
  };

  const renderDestination = () => renderHook(() => useDestinationUpload({ onDenied: vi.fn() }));

  it('refuses a changed request while the first outcome is unresolved', async () => {
    api.on('post', UPLOAD, inTurn<UploadDestinationAccepted>(dropConnection, accepted));
    const { result } = renderDestination();

    await act(async () => {
      await result.current.submit(parts);
    });
    expect(result.current.pending?.file).toBe(file);
    const key = result.current.pending?.key;

    await act(async () => {
      await result.current.submit({ ...parts, timezone: 'Europe/Paris' });
    });
    await act(async () => {
      await result.current.submit({ ...parts, file: new File(['a,b\n1,2'], 'data.csv') });
    });

    expect(uploads(api)).toHaveLength(1);
    expect(result.current.pending?.key).toBe(key);

    await act(async () => {
      await result.current.submit(parts);
    });

    expect(uploads(api)).toHaveLength(2);
    expect(sentKeys()[1]).toBe(key);
    expect(uploads(api)[1].get('file')).toBe(file);
    expect(result.current.pending).toBeNull();
    expect(result.current.accepted?.job_id).toBe('cccccccc-1111-4222-8333-444444444444');
  });

  it('sends once when the same render submits twice before either settles', async () => {
    const lost = deferredReply<UploadDestinationAccepted>();
    api.on('post', UPLOAD, inTurn(lost.promise, accepted));
    const { result } = renderDestination();
    const submit = result.current.submit;

    let first: Promise<unknown> = Promise.resolve();
    let second: Promise<unknown> = Promise.resolve();
    act(() => {
      first = submit(parts);
      second = submit({ ...parts, timezone: 'Europe/Paris' });
    });

    expect(uploads(api)).toHaveLength(1);
    await expect(second).resolves.toBeNull();
    const key = sentKeys()[0];

    await act(async () => {
      lost.reject(new TypeError('Failed to fetch'));
      await first;
    });
    expect(result.current.pending?.key).toBe(key);
    expect(result.current.pending?.file).toBe(file);
    expect(result.current.failure).toEqual({ kind: 'uncertain', reason: 'network' });

    await act(async () => {
      await result.current.retry();
    });

    expect(uploads(api)).toHaveLength(2);
    expect(sentKeys()[1]).toBe(key);
    expect(uploads(api)[1].get('file')).toBe(file);
    expect(result.current.pending).toBeNull();
    expect(result.current.accepted?.job_id).toBe('cccccccc-1111-4222-8333-444444444444');
  });

  async function submitFailing(failure: Reply<UploadDestinationAccepted>) {
    api.on('post', UPLOAD, inTurn(failure, accepted));
    const { result } = renderDestination();
    await act(async () => {
      await result.current.submit(parts);
    });
    return result;
  }

  it.each([
    [
      'a different file with the same name, size and lastModified',
      {
        file: new File(['x,y\n9,9'], 'data.csv', {
          type: 'text/csv',
          lastModified: file.lastModified,
        }),
      },
    ],
    ['a different file kind', { fileKind: 'assay' as const }],
    [
      'a different destination',
      { destination: { ...parts.destination, unit_id: 'dddddddd-1111-4222-8333-444444444444' } },
    ],
    ['a different ETag', { etag: '"experiment:ffffffff-1111-4222-8333-444444444444:4"' }],
  ])('sends nothing for %s while the first outcome is unresolved', async (_case, change) => {
    const result = await submitFailing(dropConnection);
    const [key] = sentKeys();

    let sent: unknown;
    await act(async () => {
      sent = await result.current.submit({ ...parts, ...change });
    });

    expect(sent).toBeNull();
    expect(sentKeys()).toEqual([key]);
    expect(result.current.pending?.key).toBe(key);
    expect(result.current.pending?.file).toBe(file);
  });

  it.each([
    ['409 command_busy', refusal(409, { code: 'command_busy' })],
    ['a network failure', dropConnection],
    ['a 5xx', refusal(503, 'Service Unavailable')],
    [
      'an undecodable response',
      new Response('<html>', { headers: { 'Content-Type': 'application/json' } }),
    ],
  ])('keeps the key and the request after %s and replays both', async (_case, failure) => {
    const result = await submitFailing(failure);
    const [key] = sentKeys();
    expect(result.current.pending?.key).toBe(key);

    await act(async () => {
      await result.current.retry();
    });

    expect(sentKeys()).toEqual([key, key]);
    expect(uploads(api)[1].get('file')).toBe(file);
    expect(result.current.pending).toBeNull();
  });

  it('clears the key after a decided refusal so the next submit is a fresh request', async () => {
    const result = await submitFailing(refusal(409, { code: 'unit_bound' }));
    expect(result.current.pending).toBeNull();
    expect(result.current.failure).toEqual({
      kind: 'rejected',
      message: 'This planned unit already has an execution. Choose an empty unit.',
    });

    await act(async () => {
      await result.current.submit(parts);
    });

    const [first, second] = sentKeys();
    expect(second).toEqual(expect.stringMatching(/^ui-/));
    expect(second).not.toBe(first);
  });
});

describe('useUploadIngestion', () => {
  const run = plainUploadAccepted;

  beforeEach(() => void vi.useFakeTimers());
  afterEach(() => void vi.useRealTimers());

  it.each(['completed', 'superseded'] as const)(
    'leaves the processing view when a plain upload job ends %s without a result',
    async (status) => {
      api.on(
        'get',
        JOB,
        ingestionJob({
          id: run.job_id,
          data_source_id: run.data_source_id,
          run_id: run.run_id,
          status,
          current_step: 'deduplicated',
          result: null,
        })
      );
      const onUploadComplete = vi.fn();
      const { result } = renderHook(
        () =>
          useUploadIngestion({
            scopeKey: 'principal:workspace',
            onUploadComplete,
            setUploadMessage: vi.fn(),
          }),
        { wrapper: testQueryWrapper() }
      );

      act(() => {
        result.current.setAcceptedUpload({
          job_id: run.job_id,
          filename: run.filename,
          status: 'pending',
          run,
          destination: null,
          place: null,
        });
      });
      expect(result.current.isProcessing).toBe(true);

      await act(async () => vi.advanceTimersByTimeAsync(1000));
      await settle();
      expect(onUploadComplete).toHaveBeenCalled();
      expect(result.current.isProcessing).toBe(false);
      expect(result.current.isTerminalFailure).toBe(false);
      expect(result.current.isUnreportedOutcome).toBe(true);
    }
  );

  it('stops scheduled reads and keeps the outcome unresolved for an unfamiliar job state', async () => {
    const detail = ingestionJob({ id: run.job_id });
    Reflect.set(detail, 'status', 'archived_by_worker');
    api.on('get', JOB, detail);
    const onUploadComplete = vi.fn();
    const { result } = renderHook(
      () =>
        useUploadIngestion({
          scopeKey: 'principal:workspace',
          initialUpload: {
            job_id: run.job_id,
            filename: run.filename,
            status: 'pending',
            run,
            destination: null,
            place: null,
          },
          onUploadComplete,
          setUploadMessage: vi.fn(),
        }),
      { wrapper: testQueryWrapper() }
    );

    await act(async () => vi.advanceTimersByTimeAsync(60000));

    expect(result.current.jobDetail?.status).toBe('archived_by_worker');
    expect(api.requestsTo('get', JOB)).toHaveLength(1);
    expect(onUploadComplete).not.toHaveBeenCalled();
  });
});
