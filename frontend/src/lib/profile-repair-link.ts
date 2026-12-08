import { linkOptions } from '@tanstack/react-router';

export function profileRepairLink(profileId: string, revisionId: string) {
  return linkOptions({
    to: '/data-library/source-profiles/$id/repair',
    params: { id: profileId },
    search: { revision: revisionId },
  });
}
