'use client';

import { useQuery } from '@tanstack/react-query';
import { boardsAPI } from '@/lib/api/endpoints/boards';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { useCurrentUser } from '@/providers/auth-provider';

export function usePublicationReview(boardId: string) {
  const { scopeKey, isSwitching } = useCurrentUser();
  return useQuery({
    queryKey: ['publication-review', scopeKey, boardId],
    enabled: !isSwitching,
    queryFn: async ({ signal }) => {
      const board = await boardsAPI.get(boardId, { signal });
      const materials = await Promise.all(
        board.data.items.map((item) =>
          artifactsAPI.materialization(item.materialization_id, { signal })
        )
      );
      return { ...board, materials };
    },
    staleTime: Infinity,
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
}
