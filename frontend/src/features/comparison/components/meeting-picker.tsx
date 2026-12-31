import { useQuery, useQueryClient } from '@tanstack/react-query';
import { scaleQuery } from '@/lib/api/endpoints/run-scale';
import type { RunSummary } from '@/lib/api/endpoints/runs';
import { useCurrentUser } from '@/providers/auth-provider';
import { type MeetingColumn, meetingColumns } from '../lib/meeting-columns';

export function MeetingPicker({
  runs,
  catalog,
  selected,
  onSelect,
}: {
  runs: RunSummary[];
  catalog: string;
  selected: readonly MeetingColumn[];
  onSelect: (columns: MeetingColumn[]) => void;
}) {
  const { scopeKey } = useCurrentUser();
  const client = useQueryClient();
  const query = useQuery({
    queryKey: [
      'meeting-columns',
      scopeKey,
      catalog,
      runs.map((r) => [r.id, r.data_revision, r.experiment_id]),
    ],
    queryFn: ({ signal }) =>
      meetingColumns(runs, catalog, signal, (run) =>
        client.fetchQuery({
          ...scaleQuery(scopeKey, run.id, run.data_revision, catalog),
          retry: false,
        })
      ),
    retry: false,
    refetchOnWindowFocus: false,
    staleTime: 0,
  });
  async function refresh() {
    const { data } = await query.refetch();
    if (data)
      onSelect(
        selected.map(
          (old) => data.columns.find((col) => col.key === old.key) ?? { ...old, cells: new Map() }
        )
      );
  }
  if (query.isError)
    return (
      <button type="button" onClick={() => void refresh()}>
        Retry loading calculations
      </button>
    );
  if (!query.data) return <span role="status">Loading calculations…</span>;
  if (!query.data.columns.length && !query.data.incomplete)
    return <span role="status">No declared quantities, responses or window means</span>;
  return (
    <fieldset className="flex flex-wrap gap-3 border-b p-2 text-sm">
      <legend className="sr-only">Calculated columns</legend>
      {query.data.incomplete && (
        <button type="button" onClick={() => void refresh()}>
          Some results unavailable · Retry
        </button>
      )}
      {query.data.columns.map((item) => (
        <label className="flex items-center gap-1" key={item.key}>
          <input
            type="checkbox"
            checked={selected.some((c) => c.key === item.key)}
            onChange={(e) =>
              onSelect(
                e.target.checked ? [...selected, item] : selected.filter((c) => c.key !== item.key)
              )
            }
          />
          {item.name}
        </label>
      ))}
    </fieldset>
  );
}
