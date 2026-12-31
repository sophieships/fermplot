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
import { useExperimentDrop } from '../hooks/use-experiment-drop';
import type { DropItem } from '../lib/drop';
import { readingLabel } from '../lib/drop-reading';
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
  const { rows, ready, staging, files, runs, limits, editing, busy } = plan;
  const names = useId();
  const runNames = new Set([
    ...(runs.data?.keys() ?? []),
    ...rows.map((row) => row.name.trim()).filter(Boolean),
  ]);
  const locked = busy || staging.busy;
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
      <datalist id={names}>
        {[...runNames].map((name) => (
          <option key={name} value={name} />
        ))}
      </datalist>
      <ul className="divide-y border-y">
        {rows.map(({ file, item, read, problem, name, existing, runId }, index) => {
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
                  {problem ? (
                    <p className="text-destructive">Not readable · {problem}</p>
                  ) : !read ? (
                    <p>Reading…</p>
                  ) : target ? (
                    <div className="flex flex-wrap gap-2">
                      {read.kind && <span>{label}</span>}
                      {read.jobId && <DropJob id={read.jobId} />}
                      <Link className="underline" to="/runs/$id" params={{ id: target }}>
                        {read.duplicate ? 'Already imported · View run' : read.name || 'View run'}
                      </Link>
                    </div>
                  ) : (
                    <p className="text-muted-foreground">
                      {label} ·{' '}
                      <span>
                        {read.failure
                          ? 'Import paused'
                          : !read.method || open
                            ? 'Needs one answer'
                            : !name.trim() || (!runId && existing.length > 1)
                              ? 'Choose a run'
                              : 'Ready'}
                      </span>
                    </p>
                  )}
                </div>
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={busy}
                  aria-label={'Remove ' + item.path}
                  onClick={() => {
                    if (file) plan.discard(file);
                    remove(item);
                  }}
                >
                  Remove
                </Button>
              </div>
              {file && read && !target && !problem && (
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
                    <label>
                      Run {name.trim() && !existing.length && '(new)'}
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
                  </div>
                  {existing.length > 1 && (
                    <select
                      aria-label={'Matching run for ' + item.path}
                      className={SELECT_CLASS}
                      disabled={locked}
                      value={runId ?? ''}
                      onChange={(event) =>
                        plan.update(file, { runId: event.target.value || undefined })
                      }
                    >
                      <option value="">Choose a matching run</option>
                      {existing.map((run) => (
                        <option key={run.id} value={run.id}>
                          {run.name} · {run.id}
                        </option>
                      ))}
                    </select>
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
                  {open && read.kind === 'layout' && (
                    <LazyLayoutReview
                      key={read.id}
                      file={file}
                      existingId={read.id}
                      timezone={timezone}
                      busy={locked}
                      blockedReason={timezone ? null : 'Choose a timezone.'}
                      onUpload={(_, revision, kind) => void plan.approve(file, revision, kind)}
                    />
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
            </li>
          );
        })}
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
