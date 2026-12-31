import { describe, expect, it } from 'vitest';
import { APIError, NetworkError, TimeoutError, ValidationError } from '@/lib/api/errors';
import {
  classifyDestinationUploadFailure,
  type DestinationUploadRequest,
  destinationFormData,
  destinationSignature,
  unitEligibility,
} from '../upload-destination';

const file = new File(['a,b\n1,2'], 'data.csv', { type: 'text/csv', lastModified: 1 });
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

describe('destination upload request identity', () => {
  it('treats every fingerprint part as significant', () => {
    const same = (other: Omit<DestinationUploadRequest, 'key'>) =>
      destinationSignature(parts) === destinationSignature(other);
    expect(same({ ...parts })).toBe(true);
    expect(same({ ...parts, etag: '"experiment:x:4"' })).toBe(false);
    expect(same({ ...parts, timezone: 'Europe/Paris' })).toBe(false);
    expect(same({ ...parts, fileKind: 'assay' })).toBe(false);
    expect(
      same({
        ...parts,
        destination: { ...parts.destination, unit_id: 'dddddddd-1111-4222-8333-444444444444' },
      })
    ).toBe(false);
    expect(
      same({
        ...parts,
        file: new File(['a,b\n1,2'], 'data.csv', { type: 'text/csv', lastModified: 1 }),
      })
    ).toBe(false);
  });

  it('sends the closed destination JSON and never an existing-run field', () => {
    const formData = destinationFormData({ ...parts, key: 'ui-1' });
    expect(formData.get('destination')).toBe(JSON.stringify(parts.destination));
    expect(formData.get('file_kind')).toBe('timeseries');
    expect(formData.get('timezone')).toBe('UTC');
    expect(formData.get('file')).toBe(file);
    expect(formData.has('run_id')).toBe(false);
    expect(formData.has('force_reprocess')).toBe(false);
  });
});

describe('destination eligibility', () => {
  it('accepts only empty active units', () => {
    expect(unitEligibility({ current_run_id: null, retired_at: null })).toBe('eligible');
    expect(unitEligibility({ current_run_id: 'run', retired_at: null })).toBe('has_execution');
    expect(unitEligibility({ current_run_id: null, retired_at: '2026-09-05' })).toBe('retired');
  });
});

describe('destination upload failure classification', () => {
  it('keeps the exact request only for outcomes the server may already have queued', () => {
    expect(classifyDestinationUploadFailure(new NetworkError('offline'))).toEqual({
      kind: 'uncertain',
      reason: 'network',
    });
    expect(classifyDestinationUploadFailure(new TimeoutError('slow', 1000))).toEqual({
      kind: 'uncertain',
      reason: 'network',
    });
    expect(classifyDestinationUploadFailure(new APIError(503, 'Unavailable'))).toEqual({
      kind: 'uncertain',
      reason: 'network',
    });
    expect(
      classifyDestinationUploadFailure(new ValidationError('Response validation failed', null))
    ).toEqual({ kind: 'uncertain', reason: 'response' });
    expect(classifyDestinationUploadFailure(new Error('unexpected'))).toEqual({
      kind: 'uncertain',
      reason: 'response',
    });
    expect(
      classifyDestinationUploadFailure(
        new APIError(409, 'Conflict', { detail: { code: 'command_busy' } })
      )
    ).toEqual({ kind: 'busy' });
  });

  it('explains retained capacity exhaustion', () => {
    expect(
      classifyDestinationUploadFailure(
        new APIError(409, 'Conflict', { detail: { code: 'retained_capacity_exhausted' } })
      )
    ).toEqual({
      kind: 'rejected',
      message: 'The server is out of storage for uploads. Ask an administrator to free space.',
    });
  });

  it('explains a full experiment', () => {
    expect(
      classifyDestinationUploadFailure(
        new APIError(409, 'Conflict', { detail: { code: 'experiment_capacity_exceeded' } })
      )
    ).toEqual({
      kind: 'rejected',
      message: 'This experiment is full. Choose another experiment.',
    });
  });

  it('reads a 412 as a failed precondition', () => {
    expect(
      classifyDestinationUploadFailure(
        new APIError(412, 'Precondition Failed', {
          detail: { code: 'precondition_failed', current_record_revision: '5', etag: '"x"' },
        })
      )
    ).toEqual({ kind: 'precondition' });
  });

  it('rejects malformed optional metadata before classifying the code', () => {
    for (const status of [409, 412]) {
      const failure = classifyDestinationUploadFailure(
        new APIError(status, 'Refused', {
          detail: { code: 'command_busy', current_record_revision: '5', etag: 42 },
        })
      );
      expect(failure).toEqual(
        status === 412
          ? { kind: 'precondition' }
          : {
              kind: 'rejected',
              message: 'The upload was not accepted. Review the file and destination.',
            }
      );
    }
  });

  it('hides nothing behind a generic 404 and explains decided rejections', () => {
    expect(classifyDestinationUploadFailure(new APIError(404, 'Not Found'))).toEqual({
      kind: 'denied',
    });
    expect(classifyDestinationUploadFailure(new APIError(403, 'Forbidden'))).toEqual({
      kind: 'denied',
    });
    expect(
      classifyDestinationUploadFailure(
        new APIError(409, 'Conflict', { detail: { code: 'unit_bound' } })
      )
    ).toMatchObject({
      kind: 'rejected',
      message: expect.stringContaining('already has an execution'),
    });
    expect(
      classifyDestinationUploadFailure(
        new APIError(409, 'Conflict', { detail: { code: 'idempotency_key_mismatch' } })
      )
    ).toMatchObject({ kind: 'rejected', message: expect.stringContaining('Check Recent uploads') });
    expect(
      classifyDestinationUploadFailure(
        new APIError(400, 'Bad Request', { detail: 'There was an error parsing the body' })
      )
    ).toEqual({ kind: 'rejected', message: 'There was an error parsing the body' });
  });

  it('explains how to choose a valid time zone', () => {
    expect(
      classifyDestinationUploadFailure(
        new APIError(422, 'Unprocessable Content', {
          detail: { code: 'upload_timezone_invalid', message: "Invalid timezone 'Mars/Base'" },
        })
      )
    ).toEqual({
      kind: 'rejected',
      message: 'The time zone is unknown. Choose the zone used by the instrument.',
    });
  });
});
