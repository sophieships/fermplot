import { describe, expect, it } from 'vitest';
import { APIError, NetworkError, ValidationError } from '@/lib/api/errors';
import {
  classifyScreeningFailure,
  commitBlock,
  commitBlockMessage,
  commitBody,
  previewFormData,
} from '../lib/screening-import';
import { preview } from './fixtures';

const EXPIRY = Date.parse('2026-09-07T10:00:00Z');

describe('commitBlock', () => {
  it('allows a problem-free, unexpired preview', () => {
    expect(commitBlock(preview(), EXPIRY - 1000)).toBeNull();
  });

  it('blocks a file that yielded no importable row', () => {
    expect(commitBlock(preview({ batch_id: null, state: null }), EXPIRY - 1000)).toEqual({
      kind: 'nothing_to_commit',
    });
  });

  it('blocks on any problem and says how many', () => {
    const block = commitBlock(preview({ problem_total: 137 }), EXPIRY - 1000);
    expect(block).toEqual({ kind: 'problems', total: 137 });
    expect(commitBlockMessage(block!)).toContain('all or nothing');
    expect(commitBlockMessage(block!)).toContain('137');
  });

  it('blocks once the preview has expired', () => {
    expect(commitBlock(preview(), EXPIRY)).toEqual({ kind: 'expired' });
  });

  it('blocks a batch that already left the previewed state', () => {
    expect(commitBlock(preview({ state: 'published' }), EXPIRY - 1000)).toEqual({
      kind: 'already',
      state: 'published',
    });
  });
});

describe('commitBody', () => {
  it('repeats exactly what the preview said the commit must name', () => {
    expect(commitBody(preview())).toEqual({
      mode: 'culture_endpoint:v1',
      manifest_digest: preview().manifest_digest,
      expected_record_revision: '7',
      expected_context_revision: '3',
    });
  });
});

describe('previewFormData', () => {
  it('sends the bytes and the mapping as the two multipart parts', () => {
    const file = new File(['plate_key,well\n'], 'plate.csv', { type: 'text/csv' });
    const form = previewFormData({
      file,
      mapping: {
        mode: 'sample_assay:v1',
        plate_format: '384',
        columns: [
          {
            column: 'OD600',
            measurement_type_id: '88888888-8888-4888-8888-888888888888',
            unit_id: null,
          },
        ],
        timezone: null,
        method: null,
        quality: 'good',
      },
    });
    expect(form.get('file')).toBe(file);
    expect(JSON.parse(form.get('mapping') as string)).toMatchObject({
      mode: 'sample_assay:v1',
      plate_format: '384',
    });
  });
});

describe('classifyScreeningFailure', () => {
  it('reads a 412 as a stale study and keeps the revision the server named', () => {
    expect(
      classifyScreeningFailure(
        new APIError(412, 'Precondition Failed', {
          detail: { code: 'precondition_failed', current_record_revision: '9' },
        })
      )
    ).toEqual({ kind: 'stale', currentRevision: '9' });
  });

  it('reads a stale revision independently of the refusal code and other metadata', () => {
    for (const detail of [
      { current_record_revision: '9' },
      { current_record_revision: '9', code: 42, etag: false },
    ]) {
      expect(
        classifyScreeningFailure(new APIError(412, 'Precondition Failed', { detail }))
      ).toEqual({ kind: 'stale', currentRevision: '9' });
    }
    expect(
      classifyScreeningFailure(
        new APIError(409, 'Conflict', {
          detail: { code: 'command_busy', current_record_revision: 9, etag: false },
        })
      )
    ).toEqual({ kind: 'busy' });
  });

  it('turns a known refusal code into its own sentence', () => {
    const failure = classifyScreeningFailure(
      new APIError(409, 'Conflict', { detail: { code: 'screening_preview_expired' } })
    );
    expect(failure).toEqual({
      kind: 'rejected',
      message: 'This preview expired. Preview the same file again before committing it.',
    });
  });

  it('reads a lost session as denied', () => {
    expect(classifyScreeningFailure(new APIError(403, 'Forbidden', {}))).toEqual({
      kind: 'denied',
    });
  });

  it('leaves a transport failure and an undecodable response uncertain', () => {
    expect(classifyScreeningFailure(new NetworkError('offline'))).toEqual({
      kind: 'uncertain',
      reason: 'network',
    });
    expect(classifyScreeningFailure(new ValidationError('bad', {}))).toEqual({
      kind: 'uncertain',
      reason: 'response',
    });
    expect(classifyScreeningFailure(new APIError(503, 'Unavailable', {}))).toEqual({
      kind: 'uncertain',
      reason: 'network',
    });
  });

  it('refuses an unknown 4xx code without inventing a reason', () => {
    expect(
      classifyScreeningFailure(new APIError(409, 'Conflict', { detail: { code: 'surprise' } }))
    ).toEqual({
      kind: 'rejected',
      message: 'The server refused this import request. Preview the file again.',
    });
  });
});
