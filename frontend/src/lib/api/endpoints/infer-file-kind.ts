import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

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

export const inferFileKind = async (file: Blob, config: RequestConfig = {}) => {
  const formData = new FormData();
  formData.append('file', await inferenceSample(file), 'header.csv');
  return openapiRequest(
    'post',
    '/api/upload/file-kind',
    { body: formData },
    { ...config, schema: undefined }
  );
};
