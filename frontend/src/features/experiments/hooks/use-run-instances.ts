'use client';

import { useQuery } from '@tanstack/react-query';
import {
  responseInputAPI,
  type InputRunParams,
  type InputInstanceParams,
} from '@/lib/api/endpoints/response-input-discovery';
import type { ResponseInputRun } from '@/lib/validation/response-input-discovery.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { isExperimentAccessError } from '../lib/experiment-utils';

export type BindingKind = 'acquisition' | 'event' | 'phase';
function phaseBound(hours: number | null, timestamp: string | null, eventId: string | null) {
  if (hours !== null) return `${hours} h (native)`;
  return timestamp ?? (eventId ? `Event ${eventId}` : 'Open');
}
export const INPUT_PAGE_SIZE = 50;
const retry = (attempt: number, error: unknown) => !isExperimentAccessError(error) && attempt < 1;
export const runLabel = (run: ResponseInputRun) =>
  `${run.name} · ${run.membership === 'home' ? 'Home' : `Reference: ${run.reference_label}`}${run.status === 'archived' ? ' · Archived' : ''}`;
export function useResponseInputRuns(studyId: string, params: InputRunParams, enabled = true) {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: ['experiment', scopeKey, studyId, 'response-input-runs', params],
    queryFn: ({ signal }) => responseInputAPI.runs(studyId, params, { signal }),
    enabled,
    retry,
    staleTime: 0,
    gcTime: 0,
  });
}
export function useResponseInputInstances(
  studyId: string,
  run: ResponseInputRun | undefined,
  kind: BindingKind,
  params: InputInstanceParams,
  enabled = true
) {
  const { scopeKey } = useCurrentUser();
  const scopedParams = { ...params, as_reference: run?.membership === 'reference' };
  return useQuery({
    queryKey: [
      'experiment',
      scopeKey,
      studyId,
      'response-input-instances',
      run,
      kind,
      scopedParams,
    ],
    queryFn: async ({ signal }) => {
      if (kind === 'acquisition') {
        const page = await responseInputAPI.acquisitions(studyId, run!.id, scopedParams, {
          signal,
        });
        return {
          ...page,
          choices: page.acquisitions.map((row) => ({
            id: row.id,
            label: [
              row.source_kind === 'assay' ? 'Assay acquisition' : 'Time-series acquisition',
              row.instrument_label,
              row.channel_label,
              row.technical_replicate_label,
              row.id,
            ]
              .filter(Boolean)
              .join(' · '),
          })),
        };
      }
      if (kind === 'event') {
        const page = await responseInputAPI.events(studyId, run!.id, scopedParams, { signal });
        return {
          ...page,
          choices: page.events.map((row) => ({
            id: row.id,
            label: `${row.event_type} · ${row.event_ts_utc ?? 'Untimed'} · ${row.id}`,
          })),
        };
      }
      const page = await responseInputAPI.phases(studyId, run!.id, scopedParams, { signal });
      return {
        ...page,
        choices: page.phases.map((row) => ({
          id: row.id,
          label: `${row.phase_type} · ${phaseBound(row.start_time_hours, row.start_ts_utc, row.start_event_id)} – ${phaseBound(row.end_time_hours, row.end_ts_utc, row.end_event_id)} · ${row.id}`,
        })),
      };
    },
    enabled: enabled && Boolean(run),
    retry,
    staleTime: 0,
    gcTime: 0,
  });
}
