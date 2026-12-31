import type { components } from '../generated/openapi';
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
  change: NoteCreate | ({ id: string } & (components['schemas']['NoteEdit'] | { text: null })),
  key: string
) {
  const header = { 'Idempotency-Key': key };
  if (!('id' in change))
    return openapiRequest('post', collection, {
      params: { path: target, header },
      body: change,
    });
  const { id: note_id, ...body } = change;
  const params = { path: { ...target, note_id }, header };
  return body.text === null
    ? openapiRequest('delete', item, { params })
    : openapiRequest('patch', item, { params, body });
}
