import { skipToken, useQuery } from '@tanstack/react-query';
import { sourceProfilesAPI } from '@/lib/api/endpoints/source-profiles';
import { retryUnlessRefused } from '@/lib/query-client';
import { useCurrentUser } from '@/providers/auth-provider';

export function useSourceProfileRevision(
  profileId: string | undefined,
  revisionId: string | undefined
) {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: ['source-profile-revision', scopeKey, profileId, revisionId],
    queryFn:
      profileId && revisionId
        ? ({ signal }) => sourceProfilesAPI.revision(profileId, revisionId, { signal })
        : skipToken,
    retry: retryUnlessRefused,
  });
}
