import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { useDebounce } from 'use-debounce';
import { OptionSelect } from '@/components/option-select';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { curationAPI } from '@/lib/api/endpoints/curation';
import type { NoteCreate, NoteTarget } from '@/lib/api/endpoints/notes';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { getApiErrorMessage } from '@/lib/error-utils';
import { runKeys } from '@/lib/run-query-keys';
import { textareaClass } from '@/lib/textarea-class';
import { useCurrentUser } from '@/providers/auth-provider';

const pinOptions = [
  { value: 'none', label: 'No pin' },
  { value: 'time', label: 'Pin to time' },
  { value: 'reading', label: 'Pin to reading' },
];

export function NoteComposer({
  target,
  pending,
  submit,
}: {
  target: NoteTarget;
  pending: boolean;
  submit: (note: NoteCreate) => void;
}) {
  const { scopeKey } = useCurrentUser();
  const [mode, setMode] = useState('none');
  const [run, setRun] = useState(target.subject === 'run' ? target.subject_id : '');
  const [hours, setHours] = useState('');
  const [near] = useDebounce(hours, 300);
  const [metric, setMetric] = useState('');
  const [cell, setCell] = useState('');
  const timed = mode !== 'none';
  const reading = mode === 'reading';
  const experiment = target.subject === 'experiment';
  const runs = useInfiniteQuery({
    queryKey: ['note-runs', scopeKey, target.subject_id],
    initialPageParam: 0,
    queryFn: ({ pageParam }) =>
      runsAPI.list({ experiment_id: target.subject_id, limit: 100, offset: pageParam }),
    getNextPageParam: ({ offset, limit, total }) =>
      offset + limit < total ? offset + limit : undefined,
    enabled: experiment && timed,
  });
  const availableRuns = runs.data?.pages.flatMap((page) => page.runs);
  const metrics = useQuery({
    queryKey: runKeys.curationMetrics(scopeKey, run),
    queryFn: () => curationAPI.listRunCurationMetrics(run),
    enabled: reading && !!run,
  });
  const window = {
    measurementTypeId: metric,
    startHours: Number(near) - 0.5,
    endHours: Number(near) + 0.5,
  };
  const points = useQuery({
    queryKey: runKeys.curationRows(scopeKey, run, window),
    queryFn: async () => (await curationAPI.listMetricMeasurements(run, window)).measurements,
    enabled: reading && !!metric && !!near && near === hours,
  });
  const choices = points.data?.map((point) => ({
    value: JSON.stringify([point.data_source_id, point.column_name, point.row_index]),
    label: `${point.time_hours} h · ${point.curated_value_numeric ?? '—'} ${point.unit ?? ''} · ${point.column_name} · row ${point.row_index}`,
    point,
  }));
  const point = choices?.find((entry) => entry.value === cell)?.point;
  const error = (timed && runs.error) || (reading && (metrics.error || points.error));
  return (
    <form
      className="grid gap-2"
      onSubmit={(event) => {
        event.preventDefault();
        const text = String(new FormData(event.currentTarget).get('text')).trim();
        if (!text) return;
        submit({
          text,
          run_id: experiment && timed ? run : undefined,
          time_hours: mode === 'time' ? Number(hours) : undefined,
          point:
            reading && point
              ? {
                  data_source_id: point.data_source_id,
                  column_name: point.column_name,
                  row_index: point.row_index,
                }
              : undefined,
        });
      }}
    >
      <textarea
        className={textareaClass}
        aria-label="New note"
        name="text"
        placeholder="Add a note"
        maxLength={4000}
        required
      />
      <div className="flex flex-wrap items-center gap-2">
        <OptionSelect
          aria-label="Pin note"
          className="w-auto"
          value={mode}
          onChange={setMode}
          options={pinOptions}
        />
        {timed && (
          <Input
            aria-label="Elapsed hours"
            className="w-32"
            type="number"
            step="any"
            placeholder={reading ? 'Near (h)' : 'Time (h)'}
            required
            value={hours}
            onChange={(e) => {
              setHours(e.target.value);
              setCell('');
            }}
          />
        )}
        <Button
          className="ml-auto"
          size="sm"
          disabled={pending || (timed && !run) || (reading && (!point || hours !== near))}
        >
          Post note
        </Button>
      </div>
      {timed && experiment && (
        <OptionSelect
          aria-label="Run"
          value={run}
          onChange={(value) => {
            setRun(value);
            setMetric('');
            setCell('');
          }}
          options={availableRuns?.map((r) => ({ value: r.id, label: r.name })) ?? []}
          placeholder={availableRuns?.length === 0 ? 'No runs in this experiment' : 'Choose run'}
        />
      )}
      {timed && experiment && runs.hasNextPage && (
        <Button
          type="button"
          variant="outline"
          disabled={runs.isFetchingNextPage}
          onClick={() => void runs.fetchNextPage()}
        >
          Load more runs
        </Button>
      )}
      {reading && run && (
        <OptionSelect
          aria-label="Metric"
          value={metric}
          onChange={(value) => {
            setMetric(value);
            setCell('');
          }}
          options={
            metrics.data?.metrics.map((m) => ({
              value: m.id,
              label: m.label,
            })) ?? []
          }
          placeholder={
            metrics.data?.metrics.length === 0 ? 'No readings on this run' : 'Choose metric'
          }
        />
      )}
      {reading && metric && hours && (
        <OptionSelect
          aria-label="Reading"
          value={cell}
          onChange={setCell}
          options={choices ?? []}
          placeholder={
            choices?.length === 0
              ? 'No readings within 30 min. Try another time.'
              : 'Choose reading'
          }
        />
      )}
      {error && <div role="alert">{getApiErrorMessage(error)}</div>}
    </form>
  );
}
