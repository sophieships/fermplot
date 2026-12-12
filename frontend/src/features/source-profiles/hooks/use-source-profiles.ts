import { skipToken, useInfiniteQuery, useQuery } from '@tanstack/react-query';
import { uploadRefusal } from '@/features/upload/hooks/use-plain-upload';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import type { SourceProfileReceipt } from '@/lib/api/endpoints/source-profiles';
import { sourceProfilesAPI } from '@/lib/api/endpoints/source-profiles';
import { retryUnlessRefused } from '@/lib/query-client';
import { useCurrentUser } from '@/providers/auth-provider';

const PROFILE_PAGE = 25;

export function useSourceProfilePages() {
  const { scopeKey, isSwitching } = useCurrentUser();
  return useInfiniteQuery({
    queryKey: ['source-profiles', scopeKey, 'pages'],
    enabled: !isSwitching,
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam, signal }) =>
      sourceProfilesAPI.list(
        { limit: PROFILE_PAGE, ...(pageParam ? { cursor: pageParam } : {}) },
        { signal }
      ),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
  });
}

export function useSourceProfile(profileId: string) {
  const { scopeKey, isSwitching } = useCurrentUser();
  return useQuery({
    queryKey: ['source-profiles', scopeKey, profileId],
    enabled: !isSwitching,
    queryFn: ({ signal }) => sourceProfilesAPI.get(profileId, { signal }),
    retry: false,
  });
}

export function useSourceProfileRevision(profileId: string, revisionId: string | undefined) {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: ['source-profile-revision', scopeKey, profileId, revisionId],
    queryFn: revisionId
      ? ({ signal }) => sourceProfilesAPI.revision(profileId, revisionId, { signal })
      : skipToken,
    retry: retryUnlessRefused,
  });
}

export function useRetireProfile(profileId: string) {
  const { scopeKey } = useCurrentUser();
  const command = useReceiptCommand<SourceProfileReceipt>({
    invalidate: [['source-profiles', scopeKey]],
    refusal: uploadRefusal('retireSourceProfile'),
  });
  return {
    retire: () =>
      command.run(commandSignature('source_profiles.retire', [profileId]), (key) =>
        sourceProfilesAPI.retire(profileId, key)
      ),
    busy: command.busy,
    error: command.error,
  };
}
