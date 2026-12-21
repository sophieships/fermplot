import { useInfiniteQuery, useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import type { BoardPage, BoardState } from '@/lib/api/endpoints/boards';
import { boardsAPI, templatesAPI } from '@/lib/api/endpoints/boards';
import { BOARD_PAGE_DEFAULT } from '@/lib/validation/boards.schema';
import { useCurrentUser } from '@/providers/auth-provider';

export function useBoardPages(state: BoardState | undefined) {
  const { scopeKey, isSwitching } = useCurrentUser();
  return useInfiniteQuery<BoardPage>({
    queryKey: ['boards', scopeKey, state ?? 'all'],
    enabled: !isSwitching,
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam, signal }) =>
      boardsAPI.list(
        {
          limit: BOARD_PAGE_DEFAULT,
          ...(state ? { state } : {}),
          ...(pageParam ? { cursor: pageParam as string } : {}),
        },
        { signal }
      ),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    staleTime: 0,
    gcTime: 0,
  });
}

export function useBoard(boardId: string) {
  const { scopeKey, isSwitching } = useCurrentUser();
  const client = useQueryClient();
  const queryKey = ['board', scopeKey, boardId];
  return useQuery({
    queryKey,
    enabled: !isSwitching,
    queryFn: ({ signal }) => boardsAPI.get(boardId, { signal }),
    staleTime: 0,
    gcTime: 0,
    retry: (count) => count === 0 && client.getQueryData(queryKey) !== undefined,
  });
}

/**
 * The evidence every placed item shows. A board read names materializations; the payload
 * each one holds is read from the artifact graph, so the board itself stores no evidence.
 */
export function useItemMaterializations(materializationIds: readonly string[]) {
  const { scopeKey } = useCurrentUser();
  return useQueries({
    queries: materializationIds.map((id) => ({
      queryKey: ['artifact-materialization', scopeKey, id],
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        artifactsAPI.materialization(id, { signal }),
      staleTime: 0,
      gcTime: 0,
      retry: false,
    })),
  });
}

export function useTemplates(enabled = true) {
  const { scopeKey, isSwitching } = useCurrentUser();
  return useQuery({
    queryKey: ['templates', scopeKey],
    enabled: enabled && !isSwitching,
    queryFn: ({ signal }) => templatesAPI.list({ signal }),
    staleTime: 5 * 60 * 1000,
  });
}

/** The title of the starter template a board was made from, looked up by its key, or null
 *  while the catalogue is loading. The catalogue is read only when a shown board came from
 *  a template. */
export function useTemplateTitle(needed: boolean): (key: string) => string | null {
  const query = useTemplates(needed);
  const templates = query.data?.templates;
  return (key) =>
    query.isPending
      ? null
      : (templates?.find((template) => template.key === key)?.title ?? 'a starter template');
}
