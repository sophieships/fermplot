import { IconSearch } from '@tabler/icons-react';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { useCallback, useState } from 'react';
import { useDebounce } from 'use-debounce';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { DesignPageNav } from '@/features/experiments/components/design-controls';
import { DESIGN_PAGE_SIZE, plannedUnitLabel } from '@/features/experiments/lib/design-utils';
import { experimentDisplayName } from '@/features/experiments/lib/experiment-utils';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { formatTimestamp } from '@/lib/format-timestamp';
import { retryUnlessRefused } from '@/lib/query-client';
import { formatDuration } from '@/lib/run-utils';
import { humanizeCode } from '@/lib/status';
import { useCurrentUser } from '@/providers/auth-provider';
import { useDestinationContext } from '../hooks/use-destination-context';
import type { ChosenRun, SplitPlace } from '../lib/layout-split';
import { type DestinationSelection, UploadDestinationPicker } from './upload-destination-picker';
import { destinationContextBlock, UploadDestinationReview } from './upload-destination-review';

export interface SplitPicking {
  label: string;
  kind: 'run' | 'unit';
}

const NO_SELECTION: DestinationSelection = { experimentId: null, unitId: null };
const RUN_ROW_CLASS = 'flex items-start gap-2 p-3 text-sm has-[input:checked]:bg-accent/55';

function RunChoice({ onChoose }: { onChoose: (place: SplitPlace) => void }) {
  const { scopeKey } = useCurrentUser();
  const [search, setSearch] = useState('');
  const [debounced] = useDebounce(search.trim(), 300);
  const [offset, setOffset] = useState(0);
  const [chosen, setChosen] = useState<ChosenRun | null>(null);
  const params = {
    ...(debounced ? { search: debounced } : {}),
    offset,
    limit: DESIGN_PAGE_SIZE,
    sort: 'name' as const,
    order: 'asc' as const,
  };
  const query = useQuery({
    queryKey: ['split-runs', scopeKey, params],
    queryFn: ({ signal }) => runsAPI.list(params, { signal }),
    placeholderData: keepPreviousData,
    staleTime: 0,
    retry: retryUnlessRefused,
  });
  const page = query.data;
  return (
    <div className="space-y-3">
      <div className="relative">
        <IconSearch
          aria-hidden="true"
          className="text-muted-foreground absolute top-1/2 left-3 size-4 -translate-y-1/2"
        />
        <Input
          type="search"
          aria-label="Search runs"
          value={search}
          onChange={(event) => {
            setSearch(event.target.value);
            setOffset(0);
          }}
          className="h-8 pl-9"
        />
      </div>
      {query.isError ? (
        <LoadError error={query.error} onRetry={() => void query.refetch()} />
      ) : null}
      {!page ? (
        query.isError ? null : (
          <p role="status" className="text-sm">
            Loading runs…
          </p>
        )
      ) : (
        <fieldset>
          <legend className="sr-only">Runs</legend>
          <ul className="max-h-72 divide-y overflow-y-auto rounded-md border">
            {page.runs.map((run) => (
              <li key={run.id}>
                <label className={RUN_ROW_CLASS}>
                  <input
                    type="radio"
                    name="split-run"
                    aria-label={run.name}
                    aria-describedby={`run-details-${run.id}`}
                    className="accent-primary mt-1"
                    checked={chosen?.id === run.id}
                    onChange={() =>
                      setChosen({ id: run.id, name: run.name, timezone: run.timezone })
                    }
                  />
                  <span className="min-w-0">
                    <span className="block font-medium break-words">{run.name}</span>
                    <span id={`run-details-${run.id}`} className="text-muted-foreground text-xs">
                      {run.experiment_name && `${run.experiment_name} · `}
                      {humanizeCode(run.status)} ·{' '}
                      {run.run_start_ts_utc
                        ? `Started ${formatTimestamp(run.run_start_ts_utc)}`
                        : `Created ${formatTimestamp(run.created_at)}`}
                      {run.duration_hours != null && ` · ${formatDuration(run.duration_hours)}`}
                      {' · '}
                      {run.id.slice(0, 8)}
                    </span>
                  </span>
                </label>
              </li>
            ))}
          </ul>
          <DesignPageNav
            offset={offset}
            total={page.total}
            disabled={query.isFetching}
            label="Run choice pages"
            onChange={setOffset}
          />
        </fieldset>
      )}
      <DialogFooter>
        <Button
          type="button"
          disabled={chosen === null}
          onClick={() => onChoose({ kind: 'run', run: chosen })}
        >
          Use this run
        </Button>
      </DialogFooter>
    </div>
  );
}

function UnitChoice({
  study,
  onChoose,
}: {
  study: string | null;
  onChoose: (place: SplitPlace) => void;
}) {
  const [selection, setSelection] = useState<DestinationSelection>({
    experimentId: study,
    unitId: null,
  });
  const { experimentId, unitId } = selection;
  const context = useDestinationContext(experimentId, unitId, true);
  const read = context.data;
  const usable = experimentId && unitId && read && destinationContextBlock(read) === null;
  const clear = useCallback(() => setSelection(NO_SELECTION), []);
  return (
    <div className="space-y-4">
      <UploadDestinationPicker
        selection={selection}
        disabled={false}
        onChange={setSelection}
        onDenied={clear}
      />
      {experimentId && unitId && (
        <UploadDestinationReview
          context={read}
          loading={context.isPending}
          error={context.error}
          fetching={context.isFetching}
          onRefresh={() => void context.refetch()}
        />
      )}
      <DialogFooter>
        <Button
          type="button"
          disabled={!usable}
          onClick={() => {
            if (!usable) return;
            const study = experimentDisplayName(read.experiment);
            const label = `${study} · ${plannedUnitLabel(read.unit)}`;
            onChoose({ kind: 'unit', unit: { experimentId, unitId, label, etag: read.etag } });
          }}
        >
          Use this unit
        </Button>
      </DialogFooter>
    </div>
  );
}

/** Picks the existing run, or the planned unit (from `study` first), a series is read into. */
export function SplitPlaceDialog({
  picking,
  study = null,
  onClose,
  onChoose,
}: {
  picking: SplitPicking | null;
  study?: string | null;
  onClose: () => void;
  onChoose: (label: string, place: SplitPlace) => void;
}) {
  const title = picking?.kind === 'run' ? 'Run' : 'Planned unit';
  return (
    <Dialog open={picking !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[90svh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>
            {title} for {picking?.label}
          </DialogTitle>
          <DialogDescription className="sr-only">
            Choose where series {picking?.label} is read.
          </DialogDescription>
        </DialogHeader>
        {picking?.kind === 'run' && (
          <RunChoice onChoose={(place) => onChoose(picking.label, place)} />
        )}
        {picking?.kind === 'unit' && (
          <UnitChoice study={study} onChoose={(place) => onChoose(picking.label, place)} />
        )}
      </DialogContent>
    </Dialog>
  );
}
