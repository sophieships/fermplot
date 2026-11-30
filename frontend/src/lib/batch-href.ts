export function batchHref(profileId: string, revisionId: string, batchId?: string): string {
  const query = new URLSearchParams({
    revision: revisionId,
    ...(batchId ? { batch: batchId } : {}),
  });
  return `/data-library/source-profiles/${encodeURIComponent(profileId)}/batch?${query}`;
}
