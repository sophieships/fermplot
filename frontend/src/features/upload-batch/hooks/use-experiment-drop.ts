import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';
import { isAssayReader, type ReadAs } from '@/features/upload';
import { commandSignature, useCommandReplay } from '@/hooks/use-command-replay';
import { type AssayReaderOptions, sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import { uploadAPI } from '@/lib/api/endpoints/upload';
import { logError } from '@/lib/error-utils';
import { removeStored, writeStored, writeStoredJson } from '@/lib/storage';
import { useCurrentUser } from '@/providers/auth-provider';
import { loadRunIndex } from '../lib/batch-rows';
import type { DropItem } from '../lib/drop';
import { dropRetry, fileProblem, type Reading, readDrop } from '../lib/drop-reading';
import {
  type Assignment,
  analyzerChoice,
  csvSlot,
  importRow,
  profileMethod,
  proposedRun,
  resolveReading,
} from '../lib/experiment-runs';
import { useDropStage } from './use-drop-stage';

export function useExperimentDrop(
  items: DropItem[],
  timezone: string,
  onQueued?: (name: string) => void
) {
  const client = useQueryClient();
  const { scopeKey } = useCurrentUser();
  const [readings, setReadings] = useState(new Map<File, Reading>());
  const [editing, setEditing] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const seen = useRef(new Set<string>());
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
  const staging = useDropStage(async (file, id) => {
    let read: Reading;
    try {
      const source = await readDrop(file, id, seen.current);
      read = await resolveReading(file, source, scopeKey);
    } catch (error) {
      logError(error, { operation: 'inspectDrop' });
      read = { id, digest: '', error: fileProblem(error) };
    }
    setReadings((current) => new Map(current).set(file, read));
  });
  const files = items.flatMap((row) => ('file' in row ? [row.file] : []));
  const started = useRef(new Set<File>());
  useEffect(() => {
    if (staging.busy) return;
    const pending = files.filter((file) => !started.current.has(file));
    if (!pending.length) return;
    for (const file of pending) started.current.add(file);
    void staging.stage(pending);
  }, [files, staging]);
  useEffect(() => () => active.current?.abort(), []);
  function update(file: File, patch: Partial<Reading>) {
    setReadings((current) => {
      const row = current.get(file);
      return row ? new Map(current).set(file, { ...row, failure: undefined, ...patch }) : current;
    });
  }
  async function discard(file: File) {
    if (!readings.get(file)?.queued && !(await staging.discard(file))) return false;
    if (editing === file) setEditing(null);
    const row = readings.get(file);
    if (row && !row.error) seen.current.delete(row.digest);
    setReadings((current) => {
      const kept = new Map(current);
      kept.delete(file);
      return kept;
    });
    return true;
  }
  const proposals = items.map((item) =>
    proposedRun(item.path, 'file' in item ? readings.get(item.file)?.inspection : undefined)
  );
  const folders = new Map<string, number>();
  for (const { name, folderOnly } of proposals)
    if (folderOnly) folders.set(name, (folders.get(name) ?? 0) + 1);
  const rows = items.map((item, index) => {
    const file = 'file' in item ? item.file : null;
    const read = file ? readings.get(file) : undefined;
    const proposal = proposals[index];
    const sharedFolder = proposal.folderOnly && (folders.get(proposal.name) ?? 0) > 1;
    const name = read?.name ?? (sharedFolder ? '' : proposal.name);
    const key = name.trim();
    const existing = runs.data?.get(key) ?? [];
    const runId = read?.runId ?? created.current.get(key);
    const unconfirmed = read?.name === undefined && proposal.fromFileName;
    const needsRun = !key || (!runId && (existing.length > 0 || !!unconfirmed));
    const multiple = (read?.inspection?.vessels?.length ?? 0) > 1;
    const needsSeries = !!read?.method?.series && !read.seriesConfirmed;
    const problem = 'error' in item ? item.error : (staging.outcomeOf(item.file) ?? read?.error);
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
      needsRun,
      folder: sharedFolder ? proposal.name : '',
    };
  });
  function chooseRun(file: File, name: string, runId?: string) {
    const target = rows.find((row) => row.file === file);
    if (!target) return;
    for (const row of rows) {
      if (!row.file || row.read?.queued || row.read?.duplicate || row.multiple) continue;
      if (
        row.file === file ||
        (row.needsRun &&
          !row.read?.runId &&
          (target.name
            ? row.name.trim() === target.name.trim()
            : target.folder && row.folder === target.folder && !row.name))
      )
        update(row.file, { name, runId });
    }
  }
  function confirmSeries(revision: string) {
    for (const [file, read] of readings)
      if (read.method?.revision === revision && read.method.series)
        update(file, { seriesConfirmed: true });
  }
  const ready: Assignment[] = [];
  for (const { file, read, name, runId, needsRun, multiple, needsSeries, problem } of rows) {
    if (
      !file ||
      !read?.method ||
      read.queued ||
      read.duplicate ||
      problem ||
      needsRun ||
      multiple ||
      needsSeries ||
      editing === file
    )
      continue;
    ready.push({ file, read, name: name.trim(), runId, method: read.method });
  }
  async function change(file: File, read: Reading, kind: ReadAs) {
    setEditing(null);
    const method = kind === 'timeseries' || kind === 'assay' ? { kind } : undefined;
    update(file, {
      kind,
      method,
      answered: true,
      seriesConfirmed: false,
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

  function mapAnalyzer(file: File, read: Reading, reader: AssayReaderOptions) {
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

  async function approve(file: File, revision: string) {
    const source = readings.get(file);
    if (!source) return;
    setEditing(null);
    setBusy(true);
    const controller = new AbortController();
    active.current = controller;
    const inspect = (read: Reading) =>
      sourceFilesAPI.inspect(
        read.id,
        { sheet: null, headerRow: null },
        { signal: controller.signal, retry: dropRetry }
      );
    try {
      const inspection = await inspect(source);
      const match = inspection.matches.find((m) => m.profile.revision.id === revision);
      if (!match) {
        update(file, {
          inspection,
          method: undefined,
          failure: 'Layout changed. Review it again.',
        });
        return;
      }
      const method = await profileMethod(match);
      update(file, { inspection, method, answered: true, seriesConfirmed: false });
      const fingerprint = inspection.layout_fingerprint ?? source.inspection?.layout_fingerprint;
      if (!fingerprint) return;
      for (const [other, read] of readings) {
        if (controller.signal.aborted) return;
        if (
          read.queued ||
          read.error ||
          read.answered ||
          read.method ||
          read.kind !== 'layout' ||
          other === file
        )
          continue;
        if (read.inspection?.layout_fingerprint !== fingerprint) continue;
        try {
          const refreshed = await inspect(read);
          if (
            refreshed.matches.some((m) => m.kind === 'exact' && m.profile.revision.id === revision)
          )
            update(other, {
              inspection: refreshed,
              method,
              answered: true,
              seriesConfirmed: false,
            });
        } catch (error) {
          logError(error, { operation: 'checkApprovedLayout' });
          update(other, { failure: fileProblem(error) });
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
        const runId = row.runId ?? created.current.get(row.name);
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
          if (!runId) created.current.set(row.name, result.run_id);
          update(row.file, { queued: result.run_id, jobId: result.job_id, name: row.name });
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
    ready,
    files,
    staging,
    editing,
    setEditing,
    runs,
    limits,
    change,
    chooseRun,
    confirmSeries,
    discard,
    mapAnalyzer,
    approve,
    update,
    confirm,
    busy,
  };
}
