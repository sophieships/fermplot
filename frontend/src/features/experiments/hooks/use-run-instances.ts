'use client';

import { skipToken, useQuery } from '@tanstack/react-query';
import {
  type InputInstanceParams,
  type InputRunParams,
  type ResponseInputRun,
  responseInputAPI,
} from '@/lib/api/endpoints/response-input-discovery';
import { retryUnlessRefused } from '@/lib/query-client';
import { acquisitionDetailLabel } from '@/lib/series-identity';
import { useCurrentUser } from '@/providers/auth-provider';

export type BindingKind = 'acquisition' | 'event' | 'phase';
function phaseBound(hours: number | null, timestamp: string | null, eventId: string | null) {
  if (hours !== null) return `${hours} h (native)`;
  return timestamp ?? (eventId ? 'Event' : 'Open');
}
function numberRepeats(labels: string[], noun: string, offset: number) {
  return labels.map((label, position) =>
    labels.indexOf(label) === labels.lastIndexOf(label)
      ? label
      : `${label} · ${noun} ${offset + position + 1}`
  );
}
export const INPUT_PAGE_SIZE = 50;
export function runAsReference(run?: ResponseInputRun): boolean | undefined {
  if (run?.membership === 'home') return false;
  if (run?.membership === 'reference') return true;
  return undefined;
}

export function runLabel(run: ResponseInputRun): string {
  const membership =
    run.membership === 'home'
      ? 'Experiment run'
      : run.membership === 'reference'
        ? `Reference: ${run.reference_label}`
        : 'Unknown membership';
  return `${run.name} · ${membership}${run.status === 'archived' ? ' · Archived' : ''}`;
}
export function useResponseInputRuns(studyId: string, params: InputRunParams, enabled = true) {
  const { scopeKey } = useCurrentUser();
  return useQuery({
    queryKey: ['experiment', scopeKey, studyId, 'response-input-runs', params],
    queryFn: ({ signal }) => responseInputAPI.runs(studyId, params, { signal }),
    enabled,
    retry: retryUnlessRefused,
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
  const asReference = runAsReference(run);
  const scopedParams = { ...params, as_reference: asReference };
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
    queryFn:
      enabled && run && asReference !== undefined
        ? async ({ signal }) => {
            if (kind === 'acquisition') {
              const page = await responseInputAPI.acquisitions(studyId, run.id, scopedParams, {
                signal,
              });
              return {
                ...page,
                choices: page.acquisitions.map((row, position) => ({
                  id: row.id,
                  label: acquisitionDetailLabel(row) ?? `Acquisition ${page.offset + position + 1}`,
                })),
              };
            }
            if (kind === 'event') {
              const page = await responseInputAPI.events(studyId, run.id, scopedParams, { signal });
              const labels = numberRepeats(
                page.events.map((row) => `${row.event_type} · ${row.event_ts_utc ?? 'Untimed'}`),
                'Event',
                page.offset
              );
              return {
                ...page,
                choices: page.events.map((row, position) => ({
                  id: row.id,
                  label: labels[position],
                  event_kind: row.event_kind,
                })),
              };
            }
            const page = await responseInputAPI.phases(studyId, run.id, scopedParams, { signal });
            const labels = numberRepeats(
              page.phases.map(
                (row) =>
                  `${row.phase_type} · ${phaseBound(row.start_time_hours, row.start_ts_utc, row.start_event_id)} – ${phaseBound(row.end_time_hours, row.end_ts_utc, row.end_event_id)}`
              ),
              'Phase',
              page.offset
            );
            return {
              ...page,
              choices: page.phases.map((row, position) => ({
                id: row.id,
                label: labels[position],
              })),
            };
          }
        : skipToken,
    retry: retryUnlessRefused,
    staleTime: 0,
    gcTime: 0,
  });
}
