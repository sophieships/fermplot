'use client';

import { useQuery } from '@tanstack/react-query';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { boardsAPI } from '@/lib/api/endpoints/boards';
import { ValidationError } from '@/lib/api/errors';
import { reportKeys } from '@/lib/report-query-keys';
import { useCurrentUser } from '@/providers/auth-provider';

export function usePublicationReview(boardId: string) {
  const { scopeKey, isSwitching } = useCurrentUser();
  return useQuery({
    queryKey: reportKeys.publicationReview(scopeKey, boardId),
    enabled: !isSwitching,
    queryFn: async ({ signal }) => {
      const board = await boardsAPI.get(boardId, { signal });
      const materials = await Promise.all(
        board.data.items.map((item) =>
          artifactsAPI.materialization(item.materialization_id, { signal }).catch((failure) => {
            if (signal.aborted) throw failure;
            throw new ValidationError(
              `The saved evidence of ${item.title} is unavailable.`,
              failure
            );
          })
        )
      );
      const narrativeVersions = await Promise.all(
        board.data.items.map(async (item, index) => {
          if (item.kind !== 'markdown:v1') return null;
          let cursor: string | undefined;
          do {
            const page = await artifactsAPI.versions(item.artifact_id, { cursor }, { signal });
            const version = page.items.find(
              (candidate) =>
                candidate.id === materials[index].version_id &&
                candidate.artifact_id === item.artifact_id
            );
            if (version) return version;
            cursor = page.next_cursor ?? undefined;
          } while (cursor);
          throw new ValidationError('The reviewed narrative version is unavailable.', null);
        })
      );
      return { ...board, materials, narrativeVersions };
    },
    staleTime: Infinity,
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
}
