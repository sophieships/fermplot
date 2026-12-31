import { useState } from 'react';
import { LoadError } from '@/components/load-error';
import { MetricPicker } from '@/components/metric-picker';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Label } from '@/components/ui/label';
import type { AssayReaderName, AssayReaderOptions } from '@/lib/api/endpoints/source-files';
import { useAssayReader } from '../hooks/use-assay-reader';
import type { ReviewFile } from '../lib/upload-destination';

const BLOCKED_REASON = 'An analyser file uploads into a run, not into a planned unit.';
const UNCHOSEN_REASON = 'Choose a metric or Not read for every key.';
const NO_METRIC_REASON = 'Map at least one key to a metric.';
const SELECT_CLASS =
  'w-full px-3 py-2 bg-background border border-input rounded-md text-sm focus:outline-none focus:ring-2 focus:ring-primary';

type Choice = { id: string; code: string; label: string } | null | undefined;

export function AssayReaderMap({
  fixedRun,
  file,
  existingId,
  reader,
  ready,
  busy,
  blocked,
  onUpload,
}: {
  fixedRun?: boolean;
  file: ReviewFile;
  existingId?: string;
  reader: AssayReaderName;
  ready: boolean;
  busy: boolean;
  blocked: boolean;
  onUpload: (
    stagedId: string,
    fields: { assay_reader: AssayReaderOptions; run_id?: string }
  ) => void;
}) {
  const [picked, setPicked] = useState<{ reader: AssayReaderName; map: Record<string, Choice> }>({
    reader,
    map: {},
  });
  const [runId, setRunId] = useState('');
  const read = useAssayReader(file, reader, existingId);
  const map = picked.reader === reader ? picked.map : {};
  const choose = (key: string, choice: Choice) =>
    setPicked({ reader, map: { ...map, [key]: choice } });
  const keys = read.keys ?? [];
  const unchosen = keys.some(({ key }) => map[key] === undefined);
  const mapped = keys.some(({ key }) => map[key]);
  const reason = blocked
    ? BLOCKED_REASON
    : !read.keys
      ? null
      : unchosen
        ? UNCHOSEN_REASON
        : !mapped
          ? NO_METRIC_REASON
          : null;

  return (
    <div className="mt-4 space-y-4">
      {read.reading && <p className="text-sm text-muted-foreground">Reading the file…</p>}
      {read.error && (
        <Alert variant="error">
          <AlertDescription>{read.error}</AlertDescription>
        </Alert>
      )}
      {read.loadError && <LoadError error={read.loadError} onRetry={read.reload} />}
      {read.keys && (
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-muted-foreground">
              <th className="py-1 font-medium">Key</th>
              <th className="py-1 font-medium">Unit</th>
              <th className="py-1 font-medium">Metric</th>
            </tr>
          </thead>
          <tbody>
            {read.keys.map(({ key, unit }) => {
              const choice = map[key];
              return (
                <tr key={key}>
                  <td className="py-1 pr-3 font-mono">{key}</td>
                  <td className="py-1 pr-3">{unit ?? ''}</td>
                  <td className="py-1">
                    <div className="flex items-center gap-3">
                      <MetricPicker
                        label={choice?.label}
                        placeholder="Choose a metric"
                        ariaLabel={`Metric for ${key}`}
                        selectedIds={choice ? [choice.id] : []}
                        onSelect={(metric) =>
                          choose(key, {
                            id: metric.id,
                            code: metric.code,
                            label: metric.display_name,
                          })
                        }
                      />
                      <Label variant="option" className="shrink-0">
                        <Checkbox
                          aria-label={`${key} not read`}
                          checked={choice === null}
                          onCheckedChange={(checked) =>
                            choose(key, checked === true ? null : undefined)
                          }
                        />
                        Not read
                      </Label>
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      {!fixedRun && !existingId && (
        <div className="space-y-1">
          <Label htmlFor="assay-reader-run">Add to run</Label>
          <select
            id="assay-reader-run"
            value={runId}
            onChange={(event) => setRunId(event.target.value)}
            className={SELECT_CLASS}
          >
            <option value="">New run</option>
            {read.runs.map((run) => (
              <option key={run.id} value={run.id}>
                {run.name}
              </option>
            ))}
          </select>
        </div>
      )}
      {reason && <p className="text-sm text-muted-foreground">{reason}</p>}
      <div className="text-center">
        <Button
          type="button"
          size="lg"
          disabled={busy || !ready || !read.stagedId || reason !== null || !read.keys}
          onClick={() => {
            if (!read.stagedId) return;
            const analytes = Object.fromEntries(
              keys.map(({ key }) => [key, map[key]?.code ?? null])
            );
            onUpload(read.stagedId, {
              assay_reader: { reader, analytes },
              ...(runId && { run_id: runId }),
            });
          }}
        >
          {existingId ? 'Use these metrics' : 'Upload'}
        </Button>
      </div>
    </div>
  );
}
