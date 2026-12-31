import type { components } from '../generated/openapi';
import { newIdempotencyKey } from '../idempotency';
import { openapiRequest } from '../openapi-client';

const collection = '/api/notes/{subject}/{subject_id}';
const item = '/api/notes/{subject}/{subject_id}/{note_id}';
export type Note = components['schemas']['NoteRead'];
export type NoteCreate = components['schemas']['NoteCreate'];
export type NoteTarget = { subject: 'run' | 'experiment'; subject_id: string };

export function getNotes(path: NoteTarget, signal: AbortSignal) {
  return openapiRequest('get', collection, { params: { path } }, { signal });
}

export function saveNote(
  target: NoteTarget,
  change: NoteCreate | { id: string; text: string | null }
) {
  const header = { 'Idempotency-Key': newIdempotencyKey() };
  if (!('id' in change))
    return openapiRequest('post', collection, {
      params: { path: target, header },
      body: change,
    });
  const params = { path: { ...target, note_id: change.id }, header };
  return change.text === null
    ? openapiRequest('delete', item, { params })
    : openapiRequest('patch', item, { params, body: { text: change.text } });
}
