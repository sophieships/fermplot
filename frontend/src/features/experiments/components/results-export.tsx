'use client';

import { useEffect, useRef, useState } from 'react';
import { z } from 'zod';
import { Button } from '@/components/ui/button';
import { Label } from '@/components/ui/label';
import type { BlobDownload } from '@/lib/api/client';
import { studyResultsAPI } from '@/lib/api/endpoints/study-results';
import { isAccessRefusal, isAPIError } from '@/lib/api/errors';
import { problemDetail, SHARED_REFUSALS } from '@/lib/api/problem';
import { downloadBlob } from '@/features/runs/lib/export';
import { designSelectClass } from '../lib/design-utils';
import { matrixParams, type MatrixSelection } from '../hooks/use-study-results';

type ExportFormat = 'csv' | 'json';

const ServerErrorDetailSchema = z.union([z.string(), z.object({ code: z.string() })]);

function serverMessage(failure: unknown): string {
  if (!isAPIError(failure)) return 'The export request did not reach the server.';
  const parsed = problemDetail(failure.body, ServerErrorDetailSchema);
  const detail =
    parsed === null
      ? failure.statusText
      : typeof parsed === 'string'
        ? parsed
        : Object.hasOwn(SHARED_REFUSALS, parsed.code)
          ? SHARED_REFUSALS[parsed.code]
          : parsed.code;
  return `The server refused this export: ${failure.status} ${detail}`;
}

function MatrixDownload({
  id,
  region,
  formatLabel,
  action,
  description,
  success,
  filename,
  disabled = false,
  request,
  onDenied,
}: {
  id: string;
  region: string;
  formatLabel: string;
  action: string;
  description: string;
  success: string;
  filename: (format: ExportFormat) => string;
  disabled?: boolean;
  request: (format: ExportFormat, signal: AbortSignal) => Promise<BlobDownload>;
  onDenied: () => void;
}) {
  const [format, setFormat] = useState<ExportFormat>('csv');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const controller = useRef<AbortController | null>(null);
  const mounted = useRef(true);
  // `busy` reaches this handler only after a render, so a second click delivered in the
  // same task would start a second identical download. The ref closes that window.
  const running = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      controller.current?.abort();
    };
  }, []);

  async function download() {
    if (running.current) return;
    running.current = true;
    setBusy(true);
    setError(null);
    setMessage(null);
    const active = new AbortController();
    controller.current = active;
    try {
      const file = await request(format, active.signal);
      if (!mounted.current || active.signal.aborted) return;
      downloadBlob(file.blob, file.filename ?? filename(format));
      setMessage(success);
    } catch (failure) {
      if (!mounted.current || active.signal.aborted) return;
      if (isAccessRefusal(failure)) {
        onDenied();
        return;
      }
      setError(serverMessage(failure));
    } finally {
      running.current = false;
      if (mounted.current && !active.signal.aborted) setBusy(false);
    }
  }

  return (
    <section aria-label={region} className="flex flex-wrap items-end gap-3">
      <div className="space-y-1">
        <Label htmlFor={id}>{formatLabel}</Label>
        <select
          id={id}
          className={`${designSelectClass} w-auto`}
          value={format}
          disabled={disabled || busy}
          onChange={(event) => setFormat(event.target.value as ExportFormat)}
        >
          <option value="csv">CSV</option>
          <option value="json">JSON</option>
        </select>
      </div>
      <Button type="button" disabled={disabled || busy} onClick={() => void download()}>
        {busy ? 'Preparing download…' : action}
      </Button>
      <p className="text-muted-foreground max-w-md text-xs">{description}</p>
      {error && (
        <p role="alert" className="text-destructive w-full text-sm">
          {error}
        </p>
      )}
      {message && (
        <p role="status" className="text-success w-full text-sm">
          {message}
        </p>
      )}
    </section>
  );
}

export function ResultsExport({
  experimentId,
  selection,
  disabled,
  onDenied,
}: {
  experimentId: string;
  selection: MatrixSelection;
  disabled: boolean;
  onDenied: () => void;
}) {
  return (
    <MatrixDownload
      id="matrix-export-format"
      region="Export results"
      formatLabel="Export format"
      action="Export current matrix"
      description="The file carries the columns, references, page and sort shown here."
      success="Downloaded the exact selection shown in the matrix."
      filename={(format) => `experiment-${experimentId}-matrix.${format}`}
      disabled={disabled}
      onDenied={onDenied}
      request={(format, signal) =>
        studyResultsAPI.exportMatrix(
          experimentId,
          { ...matrixParams(selection), format },
          { signal }
        )
      }
    />
  );
}

export function CompletionMatrixExport({
  experimentId,
  snapshotId,
  prepared,
  onDenied,
}: {
  experimentId: string;
  snapshotId: string;
  prepared: boolean;
  onDenied: () => void;
}) {
  return (
    <MatrixDownload
      id="completion-matrix-export-format"
      region="Export frozen matrix"
      formatLabel="Frozen matrix export format"
      action="Export the matrix frozen at completion"
      description={
        prepared
          ? 'The file carries the matrix exactly as this milestone froze it, not the current one.'
          : 'Responses were unavailable when this study was completed, so the server refuses this export with completion_responses_unavailable.'
      }
      success="Downloaded the matrix frozen at completion."
      filename={(format) => `experiment-${experimentId}-completion-${snapshotId}.${format}`}
      onDenied={onDenied}
      request={(format, signal) =>
        studyResultsAPI.exportMatrix(
          experimentId,
          { completion_snapshot_id: snapshotId, format },
          { signal }
        )
      }
    />
  );
}
