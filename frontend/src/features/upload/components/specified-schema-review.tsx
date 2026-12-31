import { skipToken, useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { LoadError } from '@/components/load-error';
import { MetricPicker } from '@/components/metric-picker';
import { Button } from '@/components/ui/button';
import { Label } from '@/components/ui/label';
import { useUnitCatalogue } from '@/hooks/use-unit-symbols';
import type { MetricListItem } from '@/lib/api/endpoints/metrics';
import { type SpecifiedSchemaUpload, sourceFilesAPI } from '@/lib/api/endpoints/source-files';
import { useCurrentUser } from '@/providers/auth-provider';
import { useStagedFile } from '../hooks/use-staged-file';
import { boundRefusal, CommandError, ReasonedButton } from './layout-review-approve';
import { LayoutRefusalAlert, LayoutReviewPreview } from './layout-review-preview';
import { SELECT_CLASS } from './upload-read-options';

function HeaderExample() {
  const [metric, setMetric] = useState<MetricListItem | null>(null);
  const units = useUnitCatalogue();
  const symbol = metric?.default_unit_id && units.symbols.get(metric.default_unit_id);
  return (
    <div className="mt-2 grid max-w-sm gap-2">
      <MetricPicker
        ariaLabel="Look up a column header"
        placeholder="Look up a column header"
        label={metric?.display_name}
        onSelect={setMetric}
      />
      {metric &&
        (units.error ? (
          <LoadError error={units.error} onRetry={units.refetch} />
        ) : symbol ? (
          <code className="select-all break-all">
            {metric.code} [{symbol}]
          </code>
        ) : !units.loading ? (
          <p>This metric needs a catalog unit before upload.</p>
        ) : null)}
    </div>
  );
}

export function SpecifiedSchemaReview({
  file,
  timezone,
  busy,
  blockedReason,
  resetConflict,
  onUpload,
}: {
  file: File;
  timezone: string;
  busy: boolean;
  blockedReason: string | null;
  resetConflict: (() => void) | null;
  onUpload: (stagedId: string, options: SpecifiedSchemaUpload) => void;
}) {
  const { scopeKey } = useCurrentUser();
  const stage = useStagedFile(file, blockedReason === null);
  const { stagedId } = stage;
  const [worksheet, setWorksheet] = useState<{ name: string; choices: string[] } | null>(null);
  const [showFormat, setShowFormat] = useState(false);
  const [corrections, setCorrections] = useState<Record<string, string>>({});
  const sheet = worksheet?.name ?? null;
  const request = { sheet, timezone, corrections };
  const review = useQuery({
    queryKey: ['source-file-specified-schema', scopeKey, stagedId, request],
    queryFn:
      stagedId && timezone && !blockedReason
        ? ({ signal }) => sourceFilesAPI.specifiedSchema(stagedId, request, { signal })
        : skipToken,
    staleTime: 0,
    retry: false,
  });
  const bound = boundRefusal(review.error);
  const current = review.isSuccess && review.fetchStatus === 'idle' ? review.data : null;
  const sheets = worksheet?.choices ?? current?.sheets ?? [];
  const unmatched = current?.columns.filter((column) => !column.matched) ?? [];
  const preview = current?.preview;
  const upload =
    current &&
    preview &&
    !preview.refusal &&
    current.upload?.preview_digest === preview.preview_digest &&
    !current.problem &&
    !unmatched.length &&
    (sheets.length < 2 || (sheet && current.sheet === sheet))
      ? current.upload
      : null;

  return (
    <section aria-labelledby="schema-heading" className="mt-6 space-y-4">
      <h3 id="schema-heading" className="text-lg font-medium">
        Review time series
      </h3>
      <details className="text-sm" onToggle={(event) => setShowFormat(event.currentTarget.open)}>
        <summary className="cursor-pointer font-medium">Header format</summary>
        <p className="mt-1 text-muted-foreground">
          For CSV or Excel (.xlsx), including Google Sheets exports, put headers in row 1 in any
          order. Use one <code>Timestamp</code>, <code>Time [h]</code>, <code>Time [min]</code>,{' '}
          <code>Time [s]</code> or <code>Time [d]</code> column. Give each measurement its catalog
          name or code and unit, such as <code>Temperature [°C]</code> or <code>ph [pH]</code>.
        </p>
        {showFormat && <HeaderExample />}
      </details>
      {stage.uncertain && !blockedReason ? (
        <LoadError error={stage.error} onRetry={stage.retry} />
      ) : (
        <CommandError error={stage.error} />
      )}
      {sheets.length > 1 && (
        <div className="space-y-1">
          <Label htmlFor="schema-sheet">Sheet</Label>
          <select
            id="schema-sheet"
            className={SELECT_CLASS}
            value={sheet ?? ''}
            disabled={busy}
            onChange={(event) => {
              setWorksheet({ name: event.target.value, choices: sheets });
              setCorrections({});
            }}
          >
            <option value="" disabled>
              Choose a sheet
            </option>
            {sheets.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
        </div>
      )}
      {(stage.busy || review.isFetching) && (
        <p role="status" className="text-sm text-muted-foreground">
          Reading the file…
        </p>
      )}
      {bound ? (
        <LayoutRefusalAlert title="Too large to preview" refusal={bound} />
      ) : review.isError ? (
        <LoadError error={review.error} onRetry={() => void review.refetch()} />
      ) : null}
      {current?.problem && (
        <p role="alert" className="text-sm">
          {current.problem}
        </p>
      )}
      {unmatched.length > 0 && (
        <ul aria-label="Unmatched headers" className="space-y-2 text-sm">
          {unmatched.map(({ header, suggestion }, index) => (
            <li key={header} className="flex flex-wrap items-center gap-2">
              <code id={`schema-header-${index}`} className="break-all">
                {header}
              </code>
              {suggestion ? (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-auto min-h-8 max-w-full whitespace-normal wrap-anywhere"
                  aria-describedby={`schema-header-${index}`}
                  disabled={busy}
                  onClick={() => setCorrections({ ...corrections, [header]: suggestion })}
                >
                  Did you mean {suggestion}?
                </Button>
              ) : (
                <span className="text-muted-foreground">Correct this header in the file.</span>
              )}
            </li>
          ))}
        </ul>
      )}
      {Object.entries(corrections).map(([header, correction]) => (
        <div key={header} className="flex flex-wrap items-center gap-2 text-sm">
          <code className="break-all">
            {header} → {correction}
          </code>
          <Button
            type="button"
            variant="ghost"
            size="xs"
            disabled={busy}
            aria-label={`Undo correction for ${header}`}
            onClick={() => {
              const next = { ...corrections };
              delete next[header];
              setCorrections(next);
            }}
          >
            Undo
          </Button>
        </div>
      ))}
      {preview?.refusal ? (
        <LayoutRefusalAlert title="Cannot read this file" refusal={preview.refusal} />
      ) : preview ? (
        <LayoutReviewPreview
          preview={preview}
          loadOmissions={async (offset) =>
            stagedId
              ? (
                  await sourceFilesAPI.specifiedSchema(stagedId, {
                    ...request,
                    omission_offset: offset,
                  })
                ).preview?.accounting?.omissions
              : undefined
          }
          zone={timezone}
          stale={!!resetConflict}
        />
      ) : null}
      {resetConflict && !blockedReason ? (
        <Button
          type="button"
          variant="outline"
          disabled={busy || !stagedId || !timezone || review.isFetching}
          onClick={() => {
            resetConflict();
            void review.refetch();
          }}
        >
          Refresh preview
        </Button>
      ) : (
        <ReasonedButton
          label="Upload"
          busy={busy || (!blockedReason && (!timezone || !upload))}
          reason={blockedReason}
          onClick={() => stagedId && upload && onUpload(stagedId, upload)}
        />
      )}
    </section>
  );
}
