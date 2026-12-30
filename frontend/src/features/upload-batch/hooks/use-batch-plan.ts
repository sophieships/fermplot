import { useQuery } from '@tanstack/react-query';
import { useCallback, useRef, useState } from 'react';
import { uploadRefusal } from '@/features/upload/hooks/use-plain-upload';
import type { SplitPlace } from '@/features/upload/lib/layout-split';
import { useDurableCommand } from '@/hooks/use-durable-command';
import type { CommandRefusal } from '@/hooks/use-receipt-command';
import type { SourceFileBatchReceipt, StagedSourceFile } from '@/lib/api/endpoints/source-files';
import { sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import type { SourceProfileRevision } from '@/lib/api/endpoints/source-profiles';
import { isAPIError } from '@/lib/api/errors';
import { problemDetail } from '@/lib/api/problem';
import { getApiErrorMessage, logError } from '@/lib/error-utils';
import { retryUnlessRefused } from '@/lib/query-client';
import { humanizeCode } from '@/lib/status';
import {
  BatchRowsRefusalSchema,
  type SourceFileBatchBody,
  SourceFileBatchBodySchema,
} from '@/lib/validation/source-file-batches.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { csvPlaces, fillRows } from '../lib/batch-fill';
import {
  asksTimezone,
  BATCH_ROW_MESSAGES,
  type BatchRow,
  batchRequest,
  holdReason,
  loadRunIndex,
  placeForRun,
  rowProblems,
} from '../lib/batch-rows';
import type { FileNameMatcher } from '../lib/file-name-template';

export const BATCH_ROWS_MAX = 1000;
const PAGE = 100;
const NOWHERE: SplitPlace = { kind: 'none' };
const planRefusal = uploadRefusal('planSourceFileBatch');

type ById<T> = Readonly<Record<string, T>>;

async function stagedFiles(revisionId: string, signal: AbortSignal) {
  const files: StagedSourceFile[] = [];
  let cursor: string | null = null;
  do {
    const page = await sourceFilesAPI.list(
      { source_profile_revision_id: revisionId, limit: PAGE, ...(cursor ? { cursor } : {}) },
      { signal }
    );
    files.push(...page.items);
    cursor = page.next_cursor;
  } while (cursor !== null && files.length < BATCH_ROWS_MAX);
  const shown = files.slice(0, BATCH_ROWS_MAX);
  shown.sort((a, b) =>
    a.original_name.localeCompare(b.original_name, undefined, { numeric: true })
  );
  return { files: shown, more: files.length > BATCH_ROWS_MAX || cursor !== null };
}

function without<T>(current: ById<T>, id: string): ById<T> {
  return Object.fromEntries(Object.entries(current).filter(([key]) => key !== id));
}

function batchRefusal(
  failure: unknown,
  onRows: (refused: ById<string>) => void
): CommandRefusal | null {
  const detail = isAPIError(failure) ? problemDetail(failure.body, BatchRowsRefusalSchema) : null;
  if (detail) {
    const message = (code: string) => BATCH_ROW_MESSAGES[code] ?? humanizeCode(code);
    onRows(Object.fromEntries(detail.errors.map((row) => [row.source_file_id, message(row.code)])));
    return { error: 'The marked rows were refused. Nothing was ingested.' };
  }
  if (isAPIError(failure) && failure.status === 412) {
    return { error: 'A study changed since its units were chosen. Choose them again.' };
  }
  return planRefusal(failure);
}

/** Lists the staged files a revision reads, gives each a destination, and plans them. */
export function useBatchPlan(
  revision: SourceProfileRevision,
  onPlanned: (batchId: string) => void
) {
  const { scopeKey } = useCurrentUser();
  const listing = useQuery({
    queryKey: ['source-file-batch-files', scopeKey, revision.id],
    queryFn: ({ signal }) => stagedFiles(revision.id, signal),
    retry: retryUnlessRefused,
  });
  const [zone, setZone] = useState<string | null>(() =>
    asksTimezone(revision.layout) ? (revision.example_timezone ?? '') : null
  );
  const [study, setStudy] = useState<string | null>(null);
  const [places, setPlaces] = useState<ById<SplitPlace>>({});
  const [zones, setZones] = useState<ById<string | null>>({});
  const [refused, setRefused] = useState<ById<string>>({});
  const [filling, setFilling] = useState(false);
  /** The rows placed by hand since the pending fill began, or null while none is pending. */
  const placedByHand = useRef<Set<string> | null>(null);
  const [fillError, setFillError] = useState<string | null>(null);
  const command = useDurableCommand<SourceFileBatchBody, SourceFileBatchReceipt>({
    operation: 'source_files.batch',
    target: revision.id,
    input: SourceFileBatchBodySchema,
    send: (body, key) => sourceFilesAPI.planBatch(body, key),
    refusal: (failure) => batchRefusal(failure, setRefused),
    onReceipt: (receipt) => onPlanned(receipt.result.id),
  });

  const rows: BatchRow[] = (listing.data?.files ?? []).map((file) => ({
    file,
    place: places[file.id] ?? NOWHERE,
    zone: zones[file.id] ?? null,
  }));
  const problems = rowProblems(rows);

  const place = useCallback((id: string, next: SplitPlace) => {
    placedByHand.current?.add(id);
    setPlaces((current) => ({ ...current, [id]: next }));
    setRefused((current) => without(current, id));
  }, []);
  const setRowZone = useCallback((id: string, next: string | null) => {
    setZones((current) => ({ ...current, [id]: next }));
    setRefused((current) => without(current, id));
  }, []);

  async function fill(resolve: () => Promise<ById<SplitPlace> | string>) {
    if (placedByHand.current) return;
    const byHand = new Set<string>();
    placedByHand.current = byHand;
    setFilling(true);
    setFillError(null);
    try {
      const filled = await resolve();
      if (typeof filled === 'string') setFillError(filled);
      else {
        const kept = Object.entries(filled).filter(([id]) => !byHand.has(id));
        setPlaces((current) => ({ ...current, ...Object.fromEntries(kept) }));
        setRefused({});
      }
    } catch (failure) {
      logError(failure, { operation: 'fillSourceFileBatch' });
      setFillError(getApiErrorMessage(failure));
    } finally {
      placedByHand.current = null;
      setFilling(false);
    }
  }
  const open = rows.filter((row) => row.file.duplicate === null);
  const fillFromTemplate = (matcher: FileNameMatcher) =>
    fill(async () => {
      const runs = await loadRunIndex();
      return Object.fromEntries(
        open.map(({ file }) => {
          const run = matcher(file.original_name);
          return [file.id, run === null ? NOWHERE : placeForRun(run, runs)];
        })
      );
    });
  const fillFromCsv = (file: Blob) =>
    fill(async () => {
      const parsed = fillRows(await file.text());
      if (typeof parsed === 'string') return parsed;
      const names = open.map(({ file: staged }) => staged.original_name);
      const shared = parsed.find((row) => names.indexOf(row.file) !== names.lastIndexOf(row.file));
      if (shared) {
        return `Several staged files are named ${shared.file}. Remove it from the CSV and choose their destinations in the table.`;
      }
      const named = await csvPlaces(parsed);
      return Object.fromEntries(
        open.flatMap(({ file: staged }) => {
          const found = named.get(staged.original_name);
          return found ? [[staged.id, found]] : [];
        })
      );
    });

  const submit = async () => {
    if (placedByHand.current) return;
    const body = batchRequest(revision.id, rows, zone);
    setRefused({});
    await command.run(body);
  };

  const held =
    (filling ? 'Destinations are being filled.' : null) ??
    holdReason(rows, problems) ??
    (Object.keys(refused).length > 0 ? 'Fix the marked rows.' : null) ??
    (zone === '' ? 'Choose a timezone.' : null);

  return {
    listing,
    rows,
    problems,
    refused,
    place,
    setRowZone,
    zone,
    setZone,
    study,
    setStudy,
    fillFromTemplate,
    fillFromCsv,
    filling,
    fillError,
    submit,
    held,
    planning: command.busy,
    error: command.error,
  };
}

export type BatchPlan = ReturnType<typeof useBatchPlan>;
