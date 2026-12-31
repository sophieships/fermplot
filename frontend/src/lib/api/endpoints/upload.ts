import { ValidationError } from '../errors';
import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';
import { classifyPlainUpload, type FileUploadOutcome } from '../upload-outcome';
import { resolutionWithDefaults } from './ingestions';

type Schemas = components['schemas'];

export type FileUploadAcceptedResponse = Schemas['FileUploadAcceptedResponse'];
export type FileUploadResponse = Schemas['FileUploadResponse'];
export type UploadDestinationAccepted = Schemas['UploadDestinationAccepted'];
export type BoundUploadDestination = Schemas['BoundUploadDestination'];
export type UploadLimits = Schemas['UploadLimits'];
export type AmbrUploadOptions = Schemas['AmbrUploadOptions'];
export type FileKind = NonNullable<Schemas['FileKindInference']['file_kind']>;
export type UploadFileKind = NonNullable<Schemas['Body_upload_file_api_upload_post']['file_kind']>;

const FILE_KIND_SAMPLE_BYTES = 64 * 1024;

/** A controller can lose its clock after thousands of good readings. */
async function inferenceSample(file: Blob) {
  const prefix = file.slice(0, FILE_KIND_SAMPLE_BYTES);
  if (file.size <= FILE_KIND_SAMPLE_BYTES) return prefix;
  const head = await prefix.text();
  const header = head.trimStart().split(/\r?\n/, 1)[0];
  if (!/\btimestamp\b/i.test(header)) return prefix;
  const half = FILE_KIND_SAMPLE_BYTES / 2;
  const first = await prefix.slice(0, half).text();
  const last = await file.slice(-half).text();
  const end = first.lastIndexOf('\n');
  const start = last.indexOf('\n');
  if (start < 0 || end < 0) return prefix;
  return new Blob([first.slice(0, end + 1), last.slice(start + 1)]);
}

function isDestinationUpload(
  outcome: FileUploadOutcome | UploadDestinationAccepted
): outcome is UploadDestinationAccepted {
  return 'result_kind' in outcome && outcome.result_kind === 'ingestion_job';
}

export const uploadAPI = {
  limits: (config: RequestConfig = {}) => openapiRequest('get', '/api/upload/limits', {}, config),

  inferFileKind: async (file: Blob, config: RequestConfig = {}) => {
    const formData = new FormData();
    formData.append('file', await inferenceSample(file), 'header.csv');
    return openapiRequest(
      'post',
      '/api/upload/file-kind',
      { body: formData },
      { ...config, schema: undefined }
    );
  },

  // The caller owns the replay key and mints a new one when any multipart field changes.
  plain: async (formData: FormData, key: string, config: RequestConfig = {}) => {
    const outcome = await openapiRequest(
      'post',
      '/api/upload',
      { body: formData, params: { header: { 'Idempotency-Key': key } } },
      config
    );
    if (!outcome) return outcome;
    if (isDestinationUpload(outcome)) throw new ValidationError('Response validation failed', null);
    const { is_duplicate = false } = outcome;
    const result = classifyPlainUpload(outcome);
    if (result.kind === 'file' && result.response.resolution_status) {
      return {
        ...result.response,
        is_duplicate,
        resolution_status: resolutionWithDefaults(result.response.resolution_status),
      };
    }
    return { ...outcome, is_duplicate };
  },

  toDestination: async (
    formData: FormData,
    key: string,
    etag: string,
    config: RequestConfig = {}
  ) => {
    const outcome = await openapiRequest(
      'post',
      '/api/upload',
      { body: formData, params: { header: { 'Idempotency-Key': key, 'If-Match': etag } } },
      config
    );
    if (!outcome || isDestinationUpload(outcome)) return outcome;
    throw new ValidationError('Response validation failed', null);
  },
};
