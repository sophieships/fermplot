import { linkOptions } from '@tanstack/react-router';

export function batchLink(profileId: string, revisionId: string, batchId?: string) {
  return linkOptions({
    to: '/data-library/source-profiles/$id/batch',
    params: { id: profileId },
    search: { revision: revisionId, batch: batchId },
  });
}
