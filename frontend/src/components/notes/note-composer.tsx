import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import { useDebounce } from 'use-debounce';
import { OptionSelect } from '@/components/option-select';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { curationAPI } from '@/lib/api/endpoints/curation';
import type { NoteCreate, NoteTarget } from '@/lib/api/endpoints/notes';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { parseElapsedHours } from '@/lib/elapsed-hours-input';
import { getApiErrorMessage } from '@/lib/error-utils';
import { formatElapsedHours, formatMeasurementValue } from '@/lib/format-measurement';
import { runKeys } from '@/lib/run-query-keys';
import { textareaClass } from '@/lib/textarea-class';
import type { PointAddress } from '@/lib/validation/curation.schema';
import { useCurrentUser } from '@/providers/auth-provider';

const pinOptions = [
  { value: 'none', label: 'No pin' },
  { value: 'time', label: 'Pin to time' },
  { value: 'reading', label: 'Pin to reading' },
];

export type ChartPin = { channel: string; hours: number; point?: PointAddress };
type Draft = {
  text: string;
  mode: string;
  run: string;
  hours: string;
  metric: string;
  cell: string;
  pin?: ChartPin;
};
export const emptyDraft: Draft = {
  text: '',
  mode: 'none',
  run: '',
  hours: '',
  metric: '',
  cell: '',
};

export function NoteComposer({
  composer: [draft, setDraft],
  target,
  pending,
  ambiguous,
  submit,
}: {
  composer: [Draft, (draft: Draft) => void];
  target: NoteTarget;
  pending: boolean;
  ambiguous: boolean;
  submit: (note: NoteCreate) => void;
}) {
  const { scopeKey } = useCurrentUser();
  const { mode, hours, metric, cell, pin } = draft;
  const [near] = useDebounce(hours, 300);
  const timed = mode !== 'none';
  const reading = mode === 'reading';
  const experiment = target.subject === 'experiment';
  const run = experiment ? draft.run : target.subject_id;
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
    enabled: reading && !pin && !!run,
  });
  const parsed = parseElapsedHours(hours);
  const hour = parsed ?? 0;
  const window = {
    measurementTypeId: metric,
    startHours: hour - 0.5,
    endHours: hour + 0.5,
  };
  const points = useQuery({
    queryKey: runKeys.curationRows(scopeKey, run, window),
    queryFn: async () => (await curationAPI.listMetricMeasurements(run, window)).measurements,
    select: (items) =>
      items
        .toSorted((a, b) => Math.abs(a.time_hours - hour) - Math.abs(b.time_hours - hour))
        .slice(0, 50),
    enabled: reading && !!metric && parsed != null && near === hours,
  });
  const choices = points.data?.map(
    ({ data_source_id, column_name, row_index, time_hours, curated_value_numeric, unit }) => {
      const point = { data_source_id, column_name, row_index };
      return {
        value: JSON.stringify(point),
        label: `${formatElapsedHours(time_hours, 3)} · ${formatMeasurementValue(curated_value_numeric)} ${unit ?? ''} · ${column_name} · row ${row_index}`,
        point,
      };
    }
  );
  const point = pin?.point ?? choices?.find((entry) => entry.value === cell)?.point;
  const blocked = ambiguous && mode === 'time';
  const disabled =
    pending ||
    blocked ||
    (timed && (!run || parsed == null)) ||
    (reading && (!point || hours !== near));
  const error = (timed && runs.error) || (reading && (metrics.error || points.error));
  return (
    <form
      className="grid gap-2"
      onSubmit={(event) => {
        event.preventDefault();
        const text = draft.text.trim();
        if (!text || disabled) return;
        submit({
          text,
          run_id: experiment && timed ? run : undefined,
          time_hours: mode === 'time' ? hour : undefined,
          point: reading ? point : undefined,
        });
      }}
    >
      <textarea
        className={textareaClass}
        aria-label="New note"
        value={draft.text}
        onChange={(e) => setDraft({ ...draft, text: e.target.value })}
        disabled={pending}
        placeholder="Add a note"
        maxLength={4000}
        required
      />
      <div className="flex flex-wrap items-center gap-2">
        <OptionSelect
          aria-label="Pin note"
          className="w-auto"
          value={mode}
          onChange={(mode) => setDraft({ ...draft, mode, pin: undefined })}
          options={ambiguous ? pinOptions.filter((p) => p.value !== 'time') : pinOptions}
        />
        {timed && (
          <Input
            aria-label="Elapsed hours"
            className="w-32"
            inputMode="decimal"
            aria-invalid={parsed === undefined}
            placeholder={reading ? 'Near (h)' : 'Time (h)'}
            required
            value={hours}
            onChange={(e) =>
              setDraft({ ...draft, hours: e.target.value, cell: '', pin: undefined })
            }
          />
        )}
        <Button className="ml-auto" size="sm" disabled={disabled}>
          Post note
        </Button>
      </div>
      {timed && parsed === undefined && (
        <p role="alert" className="text-sm text-destructive">
          Enter hours as a number, such as 1.5 or 1,5.
        </p>
      )}
      {timed && experiment && (
        <OptionSelect
          aria-label="Run"
          value={run}
          onChange={(run) => setDraft({ ...draft, run, metric: '', cell: '' })}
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
      {pin?.point && (
        <div className="text-sm wrap-anywhere">
          {pin.channel} · {pin.point.column_name} · row {pin.point.row_index}
        </div>
      )}
      {reading && run && !pin && (
        <OptionSelect
          aria-label="Metric"
          value={metric}
          onChange={(metric) => setDraft({ ...draft, metric, cell: '' })}
          options={metrics.data?.metrics.map(({ id, label }) => ({ value: id, label })) ?? []}
          placeholder={metrics.data?.metrics.length === 0 ? 'No readings' : 'Choose metric'}
        />
      )}
      {reading && metric && hours && (
        <OptionSelect
          aria-label="Reading"
          value={cell}
          onChange={(cell) => setDraft({ ...draft, cell })}
          options={choices ?? []}
          placeholder={choices?.length === 0 ? 'No readings within 30 min' : 'Choose reading'}
        />
      )}
      {blocked && <div role="alert">Separate clocks. Pick a reading or remove the pin.</div>}
      {error && <div role="alert">{getApiErrorMessage(error)}</div>}
    </form>
  );
}
