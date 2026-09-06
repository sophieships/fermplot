'use client';

import { useEffect, useRef, useState } from 'react';
import { z } from 'zod';
import { Button } from '@/components/ui/button';
import { Label } from '@/components/ui/label';
import { studyResultsAPI } from '@/lib/api/endpoints/study-results';
import { isAPIError } from '@/lib/api/errors';
import { downloadBlob } from '@/features/runs/lib/export';
import { designSelectClass } from '../lib/design-utils';
import { matrixParams, type MatrixSelection } from '../hooks/use-study-results';

const ServerErrorSchema = z.object({
  detail: z.union([z.string(), z.object({ code: z.string() })]),
});

function serverMessage(failure: unknown): string {
  if (!isAPIError(failure)) return 'The export request did not reach the server.';
  const parsed = ServerErrorSchema.safeParse(failure.body);
  const detail = parsed.success
    ? typeof parsed.data.detail === 'string'
      ? parsed.data.detail
      : parsed.data.detail.code
    : failure.statusText;
  return `The server refused this export: ${failure.status} ${detail}`;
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
  const [format, setFormat] = useState<'csv' | 'json'>('csv');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const controller = useRef<AbortController | null>(null);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      controller.current?.abort();
    };
  }, []);

  async function download() {
    if (busy) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    const request = new AbortController();
    controller.current = request;
    try {
      const file = await studyResultsAPI.exportMatrix(
        experimentId,
        { ...matrixParams(selection), format },
        { signal: request.signal }
      );
      if (!mounted.current || request.signal.aborted) return;
      downloadBlob(file.blob, file.filename ?? `experiment-${experimentId}-matrix.${format}`);
      setMessage('Downloaded the exact selection shown in the matrix.');
    } catch (failure) {
      if (!mounted.current || request.signal.aborted) return;
      if (isAPIError(failure) && [401, 403, 404].includes(failure.status)) {
        onDenied();
        return;
      }
      setError(serverMessage(failure));
    } finally {
      if (mounted.current && !request.signal.aborted) setBusy(false);
    }
  }

  return (
    <section aria-label="Export results" className="flex flex-wrap items-end gap-3">
      <div className="space-y-1">
        <Label htmlFor="matrix-export-format">Export format</Label>
        <select
          id="matrix-export-format"
          className={`${designSelectClass} w-auto`}
          value={format}
          disabled={disabled || busy}
          onChange={(event) => setFormat(event.target.value as 'csv' | 'json')}
        >
          <option value="csv">CSV</option>
          <option value="json">JSON</option>
        </select>
      </div>
      <Button type="button" disabled={disabled || busy} onClick={() => void download()}>
        {busy ? 'Preparing download…' : 'Export current matrix'}
      </Button>
      <p className="text-muted-foreground max-w-md text-xs">
        The file carries the columns, references, page and sort shown here.
      </p>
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
