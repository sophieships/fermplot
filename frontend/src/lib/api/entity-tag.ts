import type { DataRevision } from '@/lib/validation/common.schema';

// RFC 9110 §8.8.3: entity-tag = [ "W/" ] DQUOTE *etagc DQUOTE. nginx's gzip filter rewrites
// the backend's strong tag to W/"..." on every response it compresses (docker/nginx); the
// opaque tag still names the same record revision, and the backend compares If-Match and
// If-None-Match against its strong form only.
const ENTITY_TAG = /^(?:W\/)?("[\x21\x23-\x7e\x80-\xff]*")$/;

/** The opaque tag in strong form, or null when the header is absent or not an entity-tag. */
export function strongEntityTag(header: string | null): string | null {
  return header === null ? null : (ENTITY_TAG.exec(header.trim())?.[1] ?? null);
}

export function experimentEtag(experiment: { id: string; record_revision: string }): string {
  return `"experiment:${experiment.id}:${experiment.record_revision}"`;
}

export function runDataCommandHeaders(runId: string, revision: DataRevision, key: string) {
  return { 'If-Match': `"run:${runId}:${revision}"`, 'Idempotency-Key': key };
}
