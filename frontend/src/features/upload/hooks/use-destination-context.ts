'use client';

import { useQuery } from '@tanstack/react-query';
import { isExperimentAccessError } from '@/features/experiments/lib/experiment-utils';
import { experimentDesignAPI } from '@/lib/api/endpoints/experiment-design';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { APIError, ValidationError } from '@/lib/api/errors';
import { useCurrentUser } from '@/providers/auth-provider';
import { experimentEtag, type UploadDestinationContext } from '../lib/upload-destination';

/** The parent and the unit at one study revision; a revision moving between reads is a failure. */
export async function readDestinationContext(
  experimentId: string,
  unitId: string,
  signal: AbortSignal
): Promise<UploadDestinationContext> {
  const experiment = await experimentsAPI.get(experimentId, { signal });
  const etag = experimentEtag(experiment);
  const page = await experimentDesignAPI.units(
    experimentId,
    { unit_ids: [unitId], include_retired: true, limit: 1, offset: 0 },
    { signal }
  );
  if (page.etag !== etag)
    throw new ValidationError('The study changed while loading the destination. Refresh it.', null);
  const unit = page.data.units.find((row) => row.id === unitId);
  if (!unit || page.data.total !== 1) throw new APIError(404, 'Planned unit unavailable');
  return { experiment, unit, etag };
}

export function useDestinationContext(
  experimentId: string | null,
  unitId: string | null,
  enabled: boolean
) {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: ['upload-destination', scopeKey, experimentId, unitId],
    queryFn: ({ signal }) => readDestinationContext(experimentId!, unitId!, signal),
    enabled: enabled && Boolean(experimentId && unitId),
    staleTime: 0,
    gcTime: 0,
    retry: (attempt, error) => !isExperimentAccessError(error) && attempt < 1,
  });
}
