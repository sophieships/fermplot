import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';
import { isAssayReader, type ReadAs, type ReviewFile, trackReview } from '@/features/upload';
import { commandSignature, useCommandReplay } from '@/hooks/use-command-replay';
import { type AssayReaderOptions, sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import { uploadAPI } from '@/lib/api/endpoints/upload';
import { logError } from '@/lib/error-utils';
import { importText } from '@/lib/import-message';
import { removeStored, writeStored, writeStoredJson } from '@/lib/storage';
import { useCurrentUser } from '@/providers/auth-provider';
import { loadRunIndex } from '../lib/batch-rows';
import type { DropItem } from '../lib/drop';
import {
  acceptsCsv,
  dropRetry,
  duplicateFiles,
  fileProblem,
  type Reading,
  readDrop,
  type TrackDrop,
} from '../lib/drop-reading';
import {
  type Assignment,
  analyzerChoice,
  csvSlot,
  freshName,
  importRow,
  methodInspection,
  profileMethod,
  resolveReading,
} from '../lib/experiment-runs';
import { proposalsFor } from '../lib/run-proposals';
import { useDropStage } from './use-drop-stage';

export function useExperimentDrop(
  items: DropItem[],
  timezone: string,
  onQueued?: (name: string) => void
) {
  const client = useQueryClient();
  const { scopeKey } = useCurrentUser();
  const [readings, setReadings] = useState(new Map<ReviewFile, Reading>());
  const [editing, setEditing] = useState<ReviewFile | null>(null);
  const [busy, setBusy] = useState(false);
  const replay = useCommandReplay();
  const active = useRef<AbortController | null>(null);
  const created = useRef(new Map<string, string>());
  const runs = useQuery({
    queryKey: ['drop-runs', scopeKey],
    queryFn: () => loadRunIndex(),
    staleTime: Infinity,
  });
  const limits = useQuery({
    queryKey: ['upload', 'limits'],
    queryFn: ({ signal }) => uploadAPI.limits({ signal }),
    staleTime: Infinity,
  });
  const track: TrackDrop = (id, ...request) =>
    trackReview(client, scopeKey, id, ['drop', id, ...request]);
  const [inspecting, setInspecting] = useState<{ file: ReviewFile; id: string } | null>(null);
  const reviewing = useRef(new Map<ReviewFile, Reading>());
  const staging = useDropStage(async (file, id) => {
    setInspecting({ file, id });
    let read: Reading;
    try {
      const source = await readDrop(file, id, track);
      const failed = reviewing.current.get(file);
      if (failed && !source.duplicate) {
        read = {
          ...source,
          name: failed.name,
          runId: failed.queued,
          failedRun: failed.queued,
          kind: 'layout',
          answered: true,
        };
        setEditing(file);
      } else read = await resolveReading(file, source, scopeKey, timezone, track);
      reviewing.current.delete(file);
    } catch (error) {
      logError(error, { operation: 'inspectDrop' });
      read = { id, digest: '', error: fileProblem(error) };
    }
    setInspecting(null);
    setReadings((current) => new Map(current).set(file, read));
  });
  const files = items.flatMap((row) => ('file' in row ? [row.file] : []));
  const started = useRef(new Set<ReviewFile>());
  useEffect(() => {
    if (staging.busy) return;
    const pending = files.filter((file) => !started.current.has(file));
    if (!pending.length) return;
    for (const file of pending) started.current.add(file);
    void staging.stage(pending);
  }, [files, staging]);
  useEffect(() => () => active.current?.abort(), []);
  function update(file: ReviewFile, patch: Partial<Reading>) {
    setReadings((current) => {
      const row = current.get(file);
      return row ? new Map(current).set(file, { ...row, failure: undefined, ...patch }) : current;
    });
  }
  async function discard(file: ReviewFile) {
    const current = readings.get(file);
    if (!current?.queued && !current?.splitId && !(await staging.discard(file))) return false;
    if (editing === file) setEditing(null);

    setReadings((current) => {
      const kept = new Map(current);
      kept.delete(file);
      return kept;
    });
    return true;
  }
  async function reviewFailed(file: ReviewFile, failed: Reading) {
    reviewing.current.set(file, failed);
    await staging.restage(file);
  }
  const proposals = proposalsFor(items, readings, limits.data?.reactor_terms ?? []);
  const duplicates = duplicateFiles(items, readings);
  const ready: Assignment[] = [];
  const rows = items.map((item, index) => {
    const file = 'file' in item ? item.file : null;
    const read = file ? readings.get(file) : undefined;
    const proposal = proposals[index];
    const name = read?.name ?? proposal.name;
    const trimmed = name.trim();
    const existing = runs.data?.get(trimmed) ?? [];
    const key = JSON.stringify([read?.sharedRun ?? proposal.key, trimmed]);
    const runId = read?.runId ?? created.current.get(key);
    const unconfirmed = read?.name === undefined && proposal.ask;
    const needsRun = !limits.data || !trimmed || (!runId && (existing.length > 0 || unconfirmed));
    const multiple = (read?.inspection?.vessels?.length ?? 0) > 1;
    const destination = JSON.stringify([trimmed, runId]);
    const needsSeries = !!read?.method?.series && read.seriesConfirmed !== destination;
    const duplicateOf = file && duplicates.get(file);
    const problem =
      'error' in item
        ? item.error
        : duplicates.has(item.file)
          ? importText('duplicate_staged')
          : (staging.outcomeOf(item.file) ?? read?.error);
    const editable = !!file && read && !read.queued && !read.duplicate && !read.splitId && !problem;
    const state = read?.failure
      ? 'Import paused'
      : multiple || !read?.method || editing === file || needsSeries
        ? 'Needs one answer'
        : needsRun || !runs.data
          ? 'Choose a run'
          : 'Ready';
    if (
      editable &&
      file &&
      read?.method &&
      !multiple &&
      !needsRun &&
      !needsSeries &&
      editing !== file
    )
      ready.push({ file, read, key, name: trimmed, runId, method: read.method });
    return {
      item,
      file,
      read,
      name,
      existing,
      runId,
      problem,
      multiple,
      needsSeries,
      duplicateOf,
      destination,
      needsRun,
      key,
      proposal,
      state,
      editable,
    };
  });

  function chooseRun(file: ReviewFile, name: string, runId?: string) {
    const target = rows.find((row) => row.file === file);
    if (!target) return;
    for (const row of rows) {
      if (!row.file || !row.editable || row.multiple) continue;
      if (row.file === file || (row.needsRun && row.key === target.key))
        update(row.file, { name, runId });
    }
  }

  const groups = new Map<string, Map<string, (typeof rows)[number]>>();
  for (const row of rows) {
    if (
      !row.needsRun ||
      row.existing.length !== 1 ||
      !row.editable ||
      row.multiple ||
      row.read?.name !== undefined
    )
      continue;
    const date = row.existing[0].createdAt?.slice(0, 10);
    if (!date) continue;
    const groupKey = JSON.stringify([row.proposal.group, date]);
    const group = groups.get(groupKey) ?? new Map();
    group.set(row.key, row);
    groups.set(groupKey, group);
  }
  const choices = [...groups.values()]
    .filter((group) => group.size > 1)
    .map((group) =>
      [...group.values()].sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }))
    );
  function chooseGroup(group: typeof rows, create: boolean) {
    if (!runs.data) return;
    for (const row of group)
      if (row.file)
        chooseRun(
          row.file,
          create ? freshName(row.name, runs.data) : row.name,
          create ? undefined : row.existing[0].id
        );
  }
  function splitRuns(group: string) {
    const matches = new Map<string, { id: string; name: string }>();
    const ambiguous = new Set<string>();
    for (const { proposal, read, name } of rows) {
      if (proposal.group !== group || !read?.queued || read.rejected) continue;
      const label = proposal.reactor;
      if (matches.has(label) && matches.get(label)?.id !== read.queued) ambiguous.add(label);
      matches.set(label, { id: read.queued, name });
    }
    for (const label of ambiguous) matches.delete(label);
    return matches;
  }
  function splitDone(file: ReviewFile, splitId: string) {
    update(file, { splitId });
    onQueued?.(file.name);
    setEditing(null);
    void client.invalidateQueries({ queryKey: ['drop-runs', scopeKey] });
  }
  const assignment = useRef(0);
  const selected = rows.filter((row) => row.editable && row.read?.selected && !row.multiple);
  function assignSelected(name: string, runId?: string) {
    const sharedRun = ++assignment.current;
    for (const row of selected)
      if (row.file) update(row.file, { name, runId, selected: false, sharedRun });
  }
  async function change(file: ReviewFile, read: Reading, kind: ReadAs) {
    setEditing(null);
    const unmapped = (kind === 'timeseries' || kind === 'assay') && !acceptsCsv(read, kind);
    if (unmapped) {
      update(file, { kind: 'layout', method: undefined, answered: true });
      setEditing(file);
      return;
    }
    const method = kind === 'timeseries' || kind === 'assay' ? { kind } : undefined;
    update(file, {
      kind,
      method,
      answered: true,
      seriesConfirmed: undefined,
      slot: undefined,
      suggestion: undefined,
    });
    const slot = csvSlot(scopeKey, file, read);
    if (slot && method) {
      writeStored(slot, kind);
      for (const [other, row] of readings) {
        if (
          other !== file &&
          !row.queued &&
          !row.answered &&
          acceptsCsv(row, kind) &&
          !row.method?.revision &&
          csvSlot(scopeKey, other, row) === slot
        ) {
          update(other, { kind, method, answered: true });
        }
      }
    } else if (slot) removeStored(slot);
    if (!isAssayReader(kind)) return;
    setBusy(true);
    try {
      update(file, await analyzerChoice(scopeKey, read.id, kind));
    } catch (error) {
      logError(error, { operation: 'readAnalyzerKeys' });
      update(file, { failure: fileProblem(error) });
    } finally {
      setBusy(false);
    }
  }

  function mapAnalyzer(file: ReviewFile, read: Reading, reader: AssayReaderOptions) {
    if (read.slot) writeStoredJson(read.slot, reader.analytes);
    for (const [other, value] of readings) {
      if (
        !value.queued &&
        (other === file || (!value.answered && read.slot && value.slot === read.slot))
      ) {
        update(other, { answered: true, method: { kind: 'assay', reader } });
      }
    }
    setEditing(null);
  }

  async function approve(file: ReviewFile, revision: string) {
    const source = readings.get(file);
    if (!source) return;
    setEditing(null);
    setBusy(true);
    const controller = new AbortController();
    active.current = controller;
    try {
      const initial = await sourceFilesAPI.inspect(
        source.id,
        { sheet: null, headerRow: null },
        { retry: dropRetry, signal: controller.signal },
        track(source.id, 'inspection', null)
      );
      const match = initial.matches.find((m) => m.profile.revision.id === revision);
      if (!match)
        return update(file, {
          inspection: initial,
          method: undefined,
          failure: importText('layout_not_matched'),
        });
      const { method, verify } = await profileMethod(match, timezone, track);
      const inspection = await methodInspection(source.id, initial, method, track);
      const fingerprint = inspection?.layout_fingerprint ?? source.inspection?.layout_fingerprint;
      for (const [other, read] of new Map([[file, source], ...readings])) {
        if (controller.signal.aborted) return;
        if (
          other !== file &&
          (!fingerprint ||
            read.queued ||
            read.answered ||
            read.method ||
            read.kind !== 'layout' ||
            read.inspection?.layout_fingerprint !== fingerprint)
        )
          continue;
        try {
          const table =
            other === file
              ? inspection
              : await sourceFilesAPI.inspect(
                  read.id,
                  { sheet: method.sheet ?? null, headerRow: null },
                  { retry: dropRetry, signal: controller.signal },
                  track(read.id, 'inspection', method.sheet ?? null)
                );
          if (
            other !== file &&
            !table?.matches.some((m) => m.kind === 'exact' && m.profile.revision.id === revision)
          )
            continue;
          const failure = await verify(read.id);
          update(other, {
            failure,
            inspection: table,
            method: failure ? undefined : method,
            answered: true,
            seriesConfirmed: undefined,
            ...(method.sheet &&
              read.method?.sheet !== method.sheet && { name: undefined, runId: undefined }),
          });
          if (failure && other === file) return;
        } catch (error) {
          update(other, { method: undefined, failure: fileProblem(error) });
          if (other === file) return;
        }
      }
      await client.invalidateQueries({ queryKey: ['source-file-inspection', scopeKey] });
    } catch (error) {
      logError(error, { operation: 'checkApprovedLayout' });
      update(file, { method: undefined, failure: fileProblem(error) });
    } finally {
      setBusy(false);
    }
  }

  async function confirm() {
    if (busy || !timezone || !runs.data) return;
    setBusy(true);
    const controller = new AbortController();
    active.current = controller;
    try {
      for (const row of ready) {
        if (controller.signal.aborted) return;
        const runId = row.runId ?? created.current.get(row.key);
        const hold = replay.forTarget(row.read.id);
        const attempt = hold.begin(
          commandSignature('uploads.promote', [row.method, timezone, runId, row.name])
        );
        if (!attempt) continue;
        try {
          const result = await importRow(
            { ...row, runId },
            timezone,
            attempt.key,
            controller.signal
          );
          hold.confirm(attempt);
          if (!runId) created.current.set(row.key, result.run_id);
          update(row.file, {
            queued: result.run_id,
            jobId: result.job_id,
            name: row.name,
            rejected: result.status === 'failed' || result.status === 'dead_letter',
          });
          onQueued?.(row.file.name);
        } catch (error) {
          logError(error, { operation: 'importDrop' });
          hold.retain(attempt);
          update(row.file, { failure: fileProblem(error) });
        } finally {
          hold.finish();
        }
      }
      await client.invalidateQueries({ queryKey: ['drop-runs', scopeKey] });
    } finally {
      setBusy(false);
    }
  }
  return {
    rows,
    inspecting,
    ready,
    staging,
    editing,
    setEditing,
    runs,
    limits,
    change,
    choices,
    chooseGroup,
    splitRuns,
    splitDone,
    chooseRun,
    selected,
    assignSelected,
    reviewFailed,
    discard,
    mapAnalyzer,
    approve,
    update,
    confirm,
    busy,
  };
}
