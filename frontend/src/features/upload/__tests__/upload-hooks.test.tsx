import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { type ApiFetchStub, inTurn, type Reply, refusal } from '@/__tests__/fetch-stub';
import { testQueryWrapper } from '@/__tests__/query-client';
import type {
  FileUploadAcceptedResponse,
  UploadDestinationAccepted,
} from '@/lib/api/endpoints/upload';
import { useDestinationUpload } from '../hooks/use-destination-upload';
import { usePlainUpload } from '../hooks/use-plain-upload';
import { dropConnection, replayKey, stubUploadApi, UPLOAD, uploads } from './upload-api';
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

  async function submitFailing(failure: Reply<UploadDestinationAccepted>) {
    api.on('post', UPLOAD, inTurn(failure, accepted));
    const { result } = renderDestination();
    await act(async () => {
      await result.current.submit(parts);
    });
    return result;
  }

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
