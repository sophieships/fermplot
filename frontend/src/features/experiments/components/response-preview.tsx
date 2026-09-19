'use client';

import { useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import type { ResponsePreview } from '@/lib/validation/response-preview.schema';
import type { ResponsePreviewState } from '../hooks/use-response-preview';
import { INPUT_PAGE_SIZE, runLabel, useResponseInputRuns } from '../hooks/use-run-instances';
import { designSelectClass } from '../lib/design-utils';
import {
  ACCOUNTING_LABELS,
  elapsedLabel,
  previewWindowSummary,
  sourceSummary,
} from '../lib/preview-display';
import { buildSpec, sameSpec, rateAuthoringError, type SpecDraft } from '../lib/response-drafts';
import { acquisitionLabel, REASON_LABELS, scalarDisplay } from '../lib/results-display';
import { useSelectedResponseMetrics } from '../hooks/use-response-metrics';
import { RateEvidence } from './rate-evidence';
import { InputPages } from './response-bindings-editor';

function PreviewFacts({ preview }: { preview: ResponsePreview }) {
  const { snapshot } = preview;
  const unit = snapshot.units.find((row) => row.id === snapshot.spec.output.unit_id);
  const display = scalarDisplay(snapshot.result, {
    symbol: unit?.symbol ?? null,
    dimensionless: snapshot.spec.output.dimensionless,
  });
  const accounting = snapshot.result.accounting;
  return (
    <div className="space-y-3">
      <p className="text-lg font-medium">
        {display.text}
        {display.detail && (
          <span className="text-muted-foreground ml-2 text-sm font-normal">{display.detail}</span>
        )}
      </p>
      <dl className="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
        {(Object.keys(ACCOUNTING_LABELS) as Array<keyof typeof ACCOUNTING_LABELS>)
          .filter((bucket) => accounting[bucket] !== undefined)
          .map((bucket) => (
            <div key={bucket} className="flex justify-between gap-3">
              <dt>{ACCOUNTING_LABELS[bucket]}</dt>
              <dd className="font-mono tabular-nums">{accounting[bucket]}</dd>
            </div>
          ))}
        <div className="flex justify-between gap-3">
          <dt>Observations selected</dt>
          <dd className="font-mono tabular-nums">{snapshot.selected_count}</dd>
        </div>
      </dl>
      <RateEvidence scalar={snapshot.result} rate={snapshot.rate} units={snapshot.units} />
      {Object.entries(snapshot.resolver_exclusions).length > 0 && (
        <dl className="text-sm">
          {Object.entries(snapshot.resolver_exclusions).map(([reason, count]) => (
            <div key={reason} className="flex justify-between gap-3">
              <dt>
                {reason === 'log_unit_incompatible'
                  ? 'Excluded — unit incompatible with natural log'
                  : reason.replaceAll('_', ' ')}
              </dt>
              <dd>{count}</dd>
            </div>
          ))}
        </dl>
      )}
      <dl className="space-y-1 text-sm">
        <dt className="text-muted-foreground text-xs">Window used</dt>
        <dd>
          {previewWindowSummary(snapshot.window)}
          {snapshot.window.reason && ` — ${REASON_LABELS[snapshot.window.reason]}`}
        </dd>
        <dt className="text-muted-foreground text-xs">Acquisition used</dt>
        <dd className="break-all">
          {snapshot.acquisition
            ? acquisitionLabel(snapshot.acquisition)
            : 'No acquisition was resolved'}
          {snapshot.acquisition_reason && ` — ${REASON_LABELS[snapshot.acquisition_reason]}`}
        </dd>
      </dl>
      <section aria-label="Source evidence" className="space-y-1">
        <h4 className="text-muted-foreground text-xs">Source evidence</h4>
        {preview.sources.length ? (
          <ul className="divide-y text-xs">
            {preview.sources.map((source) => (
              <li key={source.data_source_id} className="py-1 break-all">
                {sourceSummary(source)}
                <span className="text-muted-foreground block">File {source.uploaded_file_id}</span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-xs">No source artifact backed the selected observations.</p>
        )}
      </section>
    </div>
  );
}

/**
 * The preview area for one response draft. The result belongs to the draft and run it names, so
 * a changed specification or a different run discards it rather than restating a stale value.
 */
export function ResponsePreviewControl({
  experimentId,
  id,
  draftKey,
  spec,
  disabled,
  preview,
  onReload,
}: {
  experimentId: string;
  id: string;
  draftKey: string;
  spec: SpecDraft;
  disabled: boolean;
  preview: ResponsePreviewState;
  onReload: () => void;
}) {
  const metrics = useSelectedResponseMetrics(
    spec.method === 'rate:v1' && spec.metricId ? [spec.metricId] : []
  );
  const rateError = rateAuthoringError(spec, metrics.data);
  const [runId, setRunId] = useState('');
  const [offset, setOffset] = useState(0);
  const [search, setSearch] = useState('');
  const runs = useResponseInputRuns(
    experimentId,
    {
      limit: INPUT_PAGE_SIZE,
      offset,
      search: search.trim() || undefined,
      include_references: true,
      include_archived: false,
    },
    !disabled
  );
  const page = !runs.error && !runs.isFetching && !disabled ? runs.data : undefined;
  const run = page?.runs.find((row) => row.id === runId);
  const built = buildSpec(spec);
  const request = preview.request;
  const mine = request?.key === draftKey;
  const stale = Boolean(
    mine && request && (request.runId !== runId || !built.ok || !sameSpec(request.spec, built.spec))
  );
  const discard = preview.discard;
  useEffect(() => {
    if (stale) discard();
  }, [discard, stale]);
  const showing = mine && !stale;
  return (
    <section aria-label="Preview on a run" className="space-y-3 rounded-md border p-3">
      <div>
        <h3 className="text-sm font-medium">Preview on run…</h3>
        <p className="text-muted-foreground text-xs">
          Evaluates this unsaved definition against one run. Nothing is saved or published, and the
          value never becomes a result.
        </p>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="block text-sm">
          Search runs
          <Input
            value={search}
            maxLength={120}
            disabled={disabled}
            onChange={(event) => {
              setSearch(event.target.value);
              setOffset(0);
              setRunId('');
            }}
          />
        </label>
        <div>
          <Label htmlFor={`${id}-preview-run`}>Run</Label>
          <select
            id={`${id}-preview-run`}
            className={designSelectClass}
            value={run?.id ?? ''}
            disabled={disabled || !page}
            onChange={(event) => setRunId(event.target.value)}
          >
            <option value="">
              {runs.error
                ? 'Runs unavailable'
                : !page
                  ? 'Loading runs…'
                  : page.runs.length
                    ? 'Choose a run'
                    : 'No matching runs'}
            </option>
            {page?.runs.map((row) => (
              <option key={row.id} value={row.id}>
                {runLabel(row)}
              </option>
            ))}
          </select>
        </div>
      </div>
      {Boolean(runs.error) && (
        <p role="alert" className="text-sm">
          Could not load runs.{' '}
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => {
              setRunId('');
              void runs.refetch();
            }}
          >
            Retry runs
          </Button>
        </p>
      )}
      <InputPages
        label="preview runs"
        offset={offset}
        total={page?.total ?? 0}
        disabled={disabled || !page}
        onChange={(value) => {
          setOffset(value);
          setRunId('');
        }}
      />
      {rateError && (
        <p role="status" className="text-sm text-muted-foreground">
          {rateError}
        </p>
      )}
      {!built.ok && (
        <ul role="alert" className="list-disc space-y-1 pl-5 text-sm">
          {built.errors.map((message) => (
            <li key={message}>{message}</li>
          ))}
        </ul>
      )}
      <div className="flex flex-wrap items-center gap-3">
        <Button
          type="button"
          size="sm"
          disabled={disabled || !run || !built.ok || Boolean(rateError) || preview.busy}
          onClick={() => {
            if (!run || !built.ok || rateError) return;
            void preview.start({ key: draftKey, runId: run.id, spec: built.spec });
          }}
        >
          Preview on this run
        </Button>
        {showing && preview.busy && (
          <>
            <span role="status" className="text-sm">
              Preparing preview…
              {/* The ticking reading is hidden from assistive technology so the live region
                  announces the state once instead of ten times a second. */}
              <span aria-hidden className="ml-1 font-mono tabular-nums">
                {elapsedLabel(preview.elapsedMs)}
              </span>
            </span>
            <Button type="button" size="sm" variant="outline" onClick={preview.cancel}>
              Cancel preview
            </Button>
          </>
        )}
        {preview.busy && !mine && (
          <span role="status" className="text-muted-foreground text-sm">
            Another response is being previewed.
          </span>
        )}
      </div>
      {showing && preview.refusal && (
        <p role="alert" className="flex flex-wrap items-center gap-3 text-sm">
          {preview.refusal.text}
          {preview.refusal.reload && (
            <Button type="button" size="sm" variant="outline" onClick={onReload}>
              Reload responses
            </Button>
          )}
        </p>
      )}
      {showing && preview.preview && (
        <section
          aria-label="Preview result"
          className="border-primary space-y-3 rounded-md border-2 p-3"
        >
          <div>
            <h3 className="text-sm font-medium">Preview, not saved</h3>
            <p className="text-muted-foreground text-xs">
              Computed from current data for {run ? runLabel(run) : 'the chosen run'}. Save the
              response definition separately; saving does not compute anything.
            </p>
          </div>
          <PreviewFacts preview={preview.preview} />
          <dl className="text-muted-foreground space-y-1 text-xs break-all">
            <dt>Specification digest</dt>
            <dd className="font-mono">{preview.preview.spec_digest}</dd>
            <dt>Input digest</dt>
            <dd className="font-mono">{preview.preview.input_digest}</dd>
            <dt>Context digest</dt>
            <dd className="font-mono">{preview.preview.context_digest}</dd>
            <dt>Approved plan registration</dt>
            <dd className="font-mono">{preview.preview.plan_registration_id}</dd>
          </dl>
        </section>
      )}
    </section>
  );
}
