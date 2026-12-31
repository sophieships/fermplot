import { Link } from '@tanstack/react-router';
import { useId } from 'react';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
  COMMON_TIMEZONES,
  fileIdentity,
  isAssayReader,
  LazyAssayReaderMap,
  LazyLayoutReview,
  type ReadAs,
  readAsLabel,
  readChoices,
  SELECT_CLASS,
  StageFiles,
} from '@/features/upload';
import { importText } from '@/lib/import-message';
import { useExperimentDrop } from '../hooks/use-experiment-drop';
import type { DropItem } from '../lib/drop';
import { readingLabel } from '../lib/drop-reading';
import { freshName } from '../lib/experiment-runs';
import { DropJob } from './drop-job';

export function ExperimentDrop({
  items,
  remove,
  timezone,
  onZone,
  onQueued,
}: {
  items: DropItem[];
  remove: (item: DropItem) => void;
  timezone: string;
  onZone: (zone: string) => void;
  onQueued?: (name: string) => void;
}) {
  const plan = useExperimentDrop(items, timezone, onQueued);
  const { rows, ready, staging, runs, limits, editing, busy } = plan;
  const files = rows.flatMap(({ file, read }) =>
    file && !read?.queued && !read?.splitId ? [file] : []
  );
  const names = useId();
  const runNames = new Set([
    ...(runs.data?.keys() ?? []),
    ...rows.map((row) => row.name.trim()).filter(Boolean),
  ]);
  const locked = busy || staging.busy;
  async function discard(item: DropItem, file: File | null) {
    if (file && !(await plan.discard(file))) return;
    remove(item);
  }
  return (
    <section className="mt-6 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-lg font-medium">Files to import</h3>
        <select
          className={SELECT_CLASS + ' max-w-56'}
          value={timezone}
          aria-label="Data timezone"
          disabled={locked}
          onChange={(event) => onZone(event.target.value)}
        >
          {!COMMON_TIMEZONES.some((zone) => zone.value === timezone) && (
            <option value={timezone}>{timezone || 'Choose a timezone'}</option>
          )}
          {COMMON_TIMEZONES.map((zone) => (
            <option key={zone.value} value={zone.value}>
              {zone.label}
            </option>
          ))}
        </select>
      </div>
      {runs.error && <LoadError error={runs.error} onRetry={() => void runs.refetch()} />}
      {limits.error && <LoadError error={limits.error} onRetry={() => void limits.refetch()} />}
      {plan.choices.map((group) => (
        <div className="flex flex-wrap items-center gap-2 text-sm" key={group[0].key}>
          <span>
            {group[0].name} to {group.at(-1)?.name} exist from{' '}
            {group[0].existing[0].createdAt?.slice(0, 10)}.
          </span>
          <Button
            disabled={locked}
            variant="outline"
            size="sm"
            onClick={() => plan.chooseGroup(group, true)}
          >
            Create {group.length} new runs
          </Button>
          <Button
            disabled={locked}
            variant="outline"
            size="sm"
            onClick={() => plan.chooseGroup(group, false)}
          >
            Add to the existing {group.length}
          </Button>
        </div>
      ))}
      <datalist id={names}>
        {[...runNames].map((name) => (
          <option key={name} value={name} />
        ))}
      </datalist>
      <ul className="divide-y border-y">
        {rows.map(
          (
            {
              file,
              item,
              read,
              problem,
              name,
              existing,
              runId,
              needsRun,
              needsSeries,
              multiple,
              folder,
              proposal,
            },
            index
          ) => {
            const newName = runs.data && existing.length ? freshName(name.trim(), runs.data) : '';
            const choices =
              file && limits.data
                ? readChoices(file, limits.data).filter((value) => value !== 'specified_schema')
                : [];
            const target = read?.duplicate ?? read?.queued;
            const open = file !== null && editing === file;
            const label = read ? readingLabel(read) : '';
            return (
              <li
                className="space-y-2 py-3 text-sm"
                key={file ? fileIdentity(file) : item.path + index}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0 [overflow-wrap:anywhere]">
                    <strong>{item.path}</strong>
                    {file && staging.failure === file && (
                      <p role="alert">{importText('drop_remove_failed')}</p>
                    )}
                    {problem ? (
                      <p className="text-destructive">Not readable · {problem}</p>
                    ) : !read ? (
                      <p>Reading…</p>
                    ) : read.splitId ? (
                      <span> · Split submitted</span>
                    ) : target ? (
                      <div className="flex flex-wrap gap-2">
                        {read.kind && <span>{label}</span>}
                        {read.rejected && (
                          <span role="alert" className="text-destructive">
                            {importText('ingestion_failed')}
                          </span>
                        )}
                        {read.jobId && <DropJob id={read.jobId} />}
                        <Link className="underline" to="/runs/$id" params={{ id: target }}>
                          {read.processing
                            ? 'Import in progress · View run'
                            : read.duplicate
                              ? 'Already imported · View run'
                              : read.name || 'View run'}
                        </Link>
                      </div>
                    ) : (
                      <p className="text-muted-foreground">
                        {label}
                        {read.method?.sheet && ' · Sheet ' + read.method.sheet} ·{' '}
                        <span>
                          {read.failure
                            ? 'Import paused'
                            : multiple || !read.method || open || needsSeries
                              ? 'Needs one answer'
                              : needsRun || !runs.data
                                ? 'Choose a run'
                                : 'Ready'}
                        </span>
                      </p>
                    )}
                  </div>
                  <Button
                    variant="ghost"
                    size="sm"
                    disabled={locked}
                    aria-label={'Remove ' + item.path}
                    onClick={() => void discard(item, file)}
                  >
                    Remove
                  </Button>
                </div>
                {file && read && !target && !problem && !read.splitId && (
                  <>
                    <div className="grid gap-2 sm:grid-cols-2">
                      <label className="min-w-0">
                        Reader
                        <select
                          className={SELECT_CLASS}
                          value={read.kind}
                          aria-label={'Reader for ' + item.path}
                          disabled={locked}
                          onChange={(event) =>
                            void plan.change(file, read, event.target.value as ReadAs)
                          }
                        >
                          {choices.map((kind) => (
                            <option key={kind} value={kind}>
                              {kind === 'layout' && read.method?.revision
                                ? 'Approved layout'
                                : readAsLabel(kind)}
                              {read.suggestion === kind ? ' (possible match)' : ''}
                            </option>
                          ))}
                        </select>
                      </label>
                      {!multiple && (
                        <label>
                          Run {runId ? '(existing)' : name.trim() && !existing.length && '(new)'}
                          {runId &&
                            existing.find((run) => run.id === runId)?.createdAt?.slice(0, 10)}
                          <Input
                            aria-label={'Run for ' + item.path}
                            value={name}
                            list={names}
                            maxLength={255}
                            disabled={locked || !runs.data}
                            onChange={(event) =>
                              plan.update(file, { name: event.target.value, runId: undefined })
                            }
                          />
                        </label>
                      )}
                    </div>
                    {read.kind === 'layout' &&
                      !read.method &&
                      read.inspection?.has_resolved_metric === false && (
                        <p>{importText('no_columns_matched_metric_catalog')}</p>
                      )}
                    {multiple && (
                      <p role="alert">
                        This file holds several runs. Import the other files first to use their
                        runs. Review the layout to split by vessel, or export separate files.
                      </p>
                    )}
                    {read.method?.series && (
                      <div className="flex flex-wrap items-center gap-2">
                        <span>Selected series · {read.method.series}</span>
                        {needsSeries && !multiple && read.method.revision && (
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={locked}
                            onClick={() =>
                              read.method?.revision && plan.confirmSeries(read.method.revision)
                            }
                          >
                            Use only {read.method.series} for this layout
                          </Button>
                        )}
                      </div>
                    )}
                    {!multiple && needsRun && runs.data && (
                      <div className="flex flex-wrap items-center gap-2">
                        {!name && folder && (
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={locked}
                            onClick={() => plan.chooseRun(file, folder)}
                          >
                            Use {folder} for files from this folder
                          </Button>
                        )}
                        {!!name.trim() && !existing.length && (
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={locked}
                            onClick={() => plan.chooseRun(file, name.trim())}
                          >
                            Use {name} as the new run name
                          </Button>
                        )}
                        {existing.map((run) => (
                          <Button
                            key={run.id}
                            size="sm"
                            variant="outline"
                            disabled={locked}
                            onClick={() => plan.chooseRun(file, run.name, run.id)}
                          >
                            Add to existing {run.name} · {run.createdAt?.slice(0, 10)}
                            {existing.length > 1 ? ' · ' + run.id : ''}
                          </Button>
                        ))}
                        {!!existing.length && (
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={locked}
                            onClick={() => plan.chooseRun(file, newName)}
                          >
                            Create new {newName}
                          </Button>
                        )}
                      </div>
                    )}
                    {read.failure && (
                      <p role="alert" className="text-destructive">
                        {read.failure}
                      </p>
                    )}
                    {read.method?.reader && (
                      <p className="text-muted-foreground [overflow-wrap:anywhere]">
                        {Object.entries(read.method.reader.analytes)
                          .map(([key, metric]) => key + ' → ' + (metric ?? 'Not read'))
                          .join(', ')}
                      </p>
                    )}
                    {multiple && read.kind !== 'layout' && (
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={locked || !!editing}
                        onClick={() => {
                          plan.update(file, { kind: 'layout', method: undefined, answered: true });
                          plan.setEditing(file);
                        }}
                      >
                        Review layout
                      </Button>
                    )}
                    {read.kind && (read.kind === 'layout' || isAssayReader(read.kind)) && (
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={locked || (!!editing && !open)}
                        onClick={() => plan.setEditing(open ? null : file)}
                      >
                        {open
                          ? 'Close review'
                          : read.kind === 'layout'
                            ? 'Review layout'
                            : 'Map metrics'}
                      </Button>
                    )}
                    {open && read.kind && isAssayReader(read.kind) && (
                      <LazyAssayReaderMap
                        file={file}
                        existingId={read.id}
                        reader={read.kind}
                        ready={!!timezone}
                        busy={locked}
                        blocked={false}
                        onUpload={(_, fields) => plan.mapAnalyzer(file, read, fields.assay_reader)}
                      />
                    )}
                  </>
                )}
                {file && (open || read?.splitId) && read?.kind === 'layout' && (
                  <LazyLayoutReview
                    key={read.id}
                    file={file}
                    existingId={read.id}
                    dropRuns={plan.splitRuns(proposal.group)}
                    onSplit={(id) => plan.splitDone(file, id)}
                    timezone={timezone}
                    busy={locked}
                    blockedReason={timezone ? null : 'Choose a timezone.'}
                    onUpload={(_, revision) => void plan.approve(file, revision)}
                  />
                )}
              </li>
            );
          }
        )}
      </ul>
      {files.length > 0 && <StageFiles files={files} staging={staging} automatic />}
      <Button
        disabled={!ready.length || locked || !!editing || !timezone || !runs.data}
        onClick={() => void plan.confirm()}
      >
        {busy
          ? 'Working…'
          : 'Confirm runs and import ' +
            ready.length +
            ' ' +
            (ready.length === 1 ? 'file' : 'files')}
      </Button>
    </section>
  );
}
