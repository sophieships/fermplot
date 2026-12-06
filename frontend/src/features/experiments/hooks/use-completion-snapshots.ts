import { skipToken, useQuery } from '@tanstack/react-query';
import { experimentActionsAPI } from '@/lib/api/endpoints/experiment-actions';
import { useCurrentUser } from '@/providers/auth-provider';

export function useCompletionSnapshots(experimentId: string, offset: number) {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: ['experiment', scopeKey, experimentId, 'completion-snapshots', offset],
    queryFn: ({ signal }) => experimentActionsAPI.snapshots(experimentId, offset, { signal }),
    retry: false,
  });
}

export function useCompletionSnapshot(
  experimentId: string,
  snapshotId: string | undefined,
  pinOffset: number
) {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: ['experiment', scopeKey, experimentId, 'completion-snapshot', snapshotId, pinOffset],
    queryFn: snapshotId
      ? ({ signal }) =>
          experimentActionsAPI.snapshot(experimentId, snapshotId, pinOffset, { signal })
      : skipToken,
    placeholderData: (previousData, previousQuery) =>
      previousData?.id === snapshotId && !previousQuery?.state.error ? previousData : undefined,
    retry: false,
  });
}
