import { useInfiniteQuery } from '@tanstack/react-query';
import { sourceProfilesAPI } from '@/lib/api/endpoints/source-profiles';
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
