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
  LazyLayoutReviewSplit,
  type ReadAs,
  type ReviewFile,
  readAsLabel,
  readChoices,
  SELECT_CLASS,
  SourceReviewProgress,
  StageFiles,
} from '@/features/upload';
import { importText } from '@/lib/import-message';
import { useExperimentDrop } from '../hooks/use-experiment-drop';
import { fileStem } from '../lib/batch-rows';
import type { DropItem } from '../lib/drop';
import { readingLabel } from '../lib/drop-reading';
import { freshName } from '../lib/experiment-runs';
import { AssignRun } from './assign-run';
import { DropJob } from './drop-job';
import { PreviousImport } from './folder-inbox';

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
  async function discard(item: DropItem, file: ReviewFile | null) {
    if (!file || (await plan.discard(file))) remove(item);
  }
  function answer(text: string, action: () => void, blocked = false) {
    return (
      <Button key={text} variant="outline" size="sm" disabled={locked || blocked} onClick={action}>
        {text}
      </Button>
    );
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
      {!!plan.selected.length && (
        <AssignRun
          names={names}
          index={runs.data}
          disabled={locked}
          count={plan.selected.length}
          assign={plan.assignSelected}
        />
      )}
      <datalist id={names}>
        {[...runNames].map((name) => (
          <option key={name} value={name} />
        ))}
      </datalist>
      <ul className="divide-y border-y">
        {rows.map((row, index) => {
          const { file, item, read, problem, name, existing, runId, multiple, proposal } = row;
          const { folder } = proposal;
          const choose = (label: string, value: string, id?: string) =>
            answer(label, () => file && plan.chooseRun(file, value, id));
          const newName = runs.data && existing.length ? freshName(name.trim(), runs.data) : '';
          const choices =
            file && limits.data
              ? readChoices(file, limits.data).filter((value) => value !== 'specified_schema')
              : [];
          const target = read?.duplicate ?? read?.queued;
          const progressId = plan.inspecting?.file === file ? plan.inspecting.id : read?.id;
          const waiting = file && 'staged' in file && !read?.queued && !read?.splitId;
          const open = file !== null && editing === file;
          const label = read ? readingLabel(read) : '';
          const split = file
            ? {
                dropRuns: plan.splitRuns(proposal.group),
                onSplit: (id: string) => plan.splitDone(file, id),
              }
            : {};
          const review = () => {
            if (!file) return;
            if (multiple && read?.kind !== 'layout')
              plan.update(file, { kind: 'layout', method: undefined, answered: true });
            plan.setEditing(open ? null : file);
          };
          return (
            <li
              className="space-y-2 py-3 text-sm"
              key={file ? fileIdentity(file) : item.path + index}
            >
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0 [overflow-wrap:anywhere]">
                  <strong>{item.path}</strong>
                  {file && 'staged' in file && file.staged.inbox && (
                    <>
                      <span> · Version {file.staged.inbox.version}</span>
                      {!read?.duplicate && file.staged.inbox.previous && (
                        <PreviousImport reading={file.staged.inbox} />
                      )}
                    </>
                  )}
                  {progressId && !open && !read?.splitId && locked && (
                    <SourceReviewProgress id={progressId} reading={!read} />
                  )}
                  {file && staging.failure === file && (
                    <p role="alert">{importText('drop_remove_failed')}</p>
                  )}
                  {row.duplicateOf ? (
                    <p>Duplicate of {row.duplicateOf}</p>
                  ) : problem ? (
                    <p className="text-destructive">Not readable · {problem}</p>
                  ) : !read ? (
                    !progressId && <p>Reading…</p>
                  ) : read.splitId ? (
                    <span> · Split submitted</span>
                  ) : target ? (
                    <div className="flex flex-wrap gap-2">
                      {read.kind && <span>{label}</span>}
                      {file && (read.jobId || read.rejected) && (
                        <DropJob
                          id={read.jobId}
                          rejected={read.rejected}
                          locked={locked || !!editing}
                          onReview={
                            'staged' in file ? undefined : () => void plan.reviewFailed(file, read)
                          }
                        />
                      )}
                      {read.duplicateName && <span>Duplicate of {read.duplicateName}</span>}
                      {read.partial &&
                        file &&
                        !open &&
                        answer('Review unread series', review, !!editing || !timezone)}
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
                      <span>{row.state}</span>
                    </p>
                  )}
                </div>
                {waiting &&
                  answer('Keep in inbox', () => {
                    if (open) plan.setEditing(null);
                    remove(item);
                  })}
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={locked}
                  aria-label={(waiting ? 'Delete from inbox ' : 'Remove ') + item.path}
                  onClick={() => void discard(item, file)}
                >
                  {waiting ? 'Delete from inbox' : 'Remove'}
                </Button>
              </div>
              {file && read && !target && !problem && !read.splitId && (
                <>
                  {!multiple && (
                    <label className="flex items-center gap-2">
                      <input
                        type="checkbox"
                        disabled={locked || !!editing}
                        checked={!!read.selected}
                        aria-label={'Select ' + item.path}
                        onChange={(event) => plan.update(file, { selected: event.target.checked })}
                      />
                      Assign together
                    </label>
                  )}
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
                        {runId && existing.find((run) => run.id === runId)?.createdAt?.slice(0, 10)}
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
                      This file holds several runs. Import the other files first to use their runs.
                      Review the layout to split by vessel, or export separate files.
                    </p>
                  )}
                  {read.method?.series && (
                    <div className="flex flex-wrap items-center gap-2">
                      <span>Selected series · {read.method.series}</span>
                      {row.needsSeries &&
                        !multiple &&
                        answer(
                          'Use only ' + read.method.series + ' for ' + (name || 'this run'),
                          () => plan.update(file, { seriesConfirmed: row.destination }),
                          row.needsRun
                        )}
                    </div>
                  )}
                  {!multiple && row.needsRun && runs.data && (
                    <div className="flex flex-wrap items-center gap-2">
                      {!name &&
                        folder &&
                        choose('Use ' + folder + ' for files from this folder', folder)}
                      {!!name.trim() &&
                        !existing.length &&
                        choose('Use ' + name + ' as the new run name', name.trim())}
                      {existing.map((run) =>
                        choose(
                          'Add to existing ' +
                            run.name +
                            ' · ' +
                            run.createdAt?.slice(0, 10) +
                            (existing.length > 1 ? ' · ' + run.id : ''),
                          run.name,
                          run.id
                        )
                      )}
                      {!!existing.length && choose('Create new ' + newName, newName)}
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
                  {(multiple ||
                    read.kind === 'layout' ||
                    (read.kind && isAssayReader(read.kind))) &&
                    answer(
                      open
                        ? 'Close review'
                        : multiple || read.kind === 'layout'
                          ? 'Review layout'
                          : 'Map metrics',
                      review,
                      !!editing && !open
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
              {file && (open || read?.splitId) && read?.partial && (
                <LazyLayoutReviewSplit
                  stagedId={read.id}
                  profile={read.partial.layout}
                  stem={fileStem(file.name)}
                  timezone={timezone || null}
                  onBack={() => plan.setEditing(null)}
                  recovery={{ recovering: false, ...split }}
                />
              )}
              {file && (open || read?.splitId) && read?.kind === 'layout' && (
                <LazyLayoutReview
                  onLeaveOut={() => void discard(item, file)}
                  key={read.id}
                  file={file}
                  existingId={read.id}
                  {...split}
                  timezone={timezone}
                  busy={locked}
                  blockedReason={timezone ? null : 'Choose a timezone.'}
                  onUpload={(_, revision) => void plan.approve(file, revision)}
                />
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
