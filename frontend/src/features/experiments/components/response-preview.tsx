import { type ReactNode, useState } from 'react';
import { CalculationDetails } from '@/components/calculation-details';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { useWhileCurrent } from '@/hooks/use-matching-preview';
import { useSelectedMetrics } from '@/hooks/use-metric-search';
import type { BalanceMethodOption } from '@/lib/api/endpoints/balance-methods';
import type { ResponsePreview } from '@/lib/api/endpoints/response-preview';
import {
  type BalanceRole,
  balanceRoleLabel,
  closureEntryMetric,
  closureSpeciesName,
  isBalanceRole,
} from '@/lib/balance-role-labels';
import { balanceDisplay, reasonLabel, scalarDisplay } from '@/lib/results-display';
import { acquisitionDetailLabel } from '@/lib/series-identity';
import { humanizeCode } from '@/lib/status';
import type { ResponsePreviewState } from '../hooks/use-response-preview';
import { INPUT_PAGE_SIZE, runLabel, useResponseInputRuns } from '../hooks/use-run-instances';
import { type BalanceDraft, buildBalanceSpec } from '../lib/balance-drafts';
import { type ClosureCatalog, closureEntryMetricIds } from '../lib/closure-drafts';
import { designSelectClass } from '../lib/design-utils';
import {
  ACCOUNTING_LABELS,
  elapsedLabel,
  previewWindowSummary,
  sourceSummary,
} from '../lib/preview-display';
import { buildSpec, rateAuthoringError, type SpecDraft } from '../lib/response-spec-drafts';
import { BalancePreviewFacts } from './balance-preview-facts';
import { MetricApprovalLink } from './metric-approval-link';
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
        {display.detail && display.detail !== 'Calculated' && (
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
      <CalculationDetails evidence={snapshot.result.calculated} />
      <RateEvidence
        scalar={snapshot.result}
        rate={snapshot.rate}
        units={snapshot.units}
        interval={preview.rate_interval}
      />
      {Object.entries(snapshot.resolver_exclusions).length > 0 && (
        <dl className="text-sm">
          {Object.entries(snapshot.resolver_exclusions).map(([reason, count]) => (
            <div key={reason} className="flex justify-between gap-3">
              <dt>
                {reason === 'log_unit_incompatible'
                  ? 'Excluded — unit incompatible with natural log'
                  : humanizeCode(reason)}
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
          {snapshot.window.reason && ` — ${reasonLabel(snapshot.window.reason)}`}
        </dd>
        <dt className="text-muted-foreground text-xs">Acquisition used</dt>
        <dd className="break-all">
          {snapshot.acquisition
            ? (acquisitionDetailLabel(snapshot.acquisition) ?? 'Acquisition')
            : 'No acquisition was resolved'}
          {snapshot.acquisition_reason && ` — ${reasonLabel(snapshot.acquisition_reason)}`}
        </dd>
      </dl>
      <section aria-label="Source evidence" className="space-y-1">
        <h4 className="text-muted-foreground text-xs">Source evidence</h4>
        {preview.sources.length ? (
          <ul className="divide-y text-xs">
            {preview.sources.map((source) => (
              <li key={source.data_source_id} className="py-1">
                {sourceSummary(source)}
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
export function ResponsePreviewControl(
  props: {
    experimentId: string;
    id: string;
    draftKey: string;
    disabled: boolean;
    preview: ResponsePreviewState;
    onReload: () => void;
  } & (
    | { spec: SpecDraft; balance?: never }
    | {
        spec?: never;
        balance: {
          draft: BalanceDraft;
          option: BalanceMethodOption;
          closureCatalog?: ClosureCatalog;
          renderFields: (outcome: { role: BalanceRole; text: string } | null) => ReactNode;
        };
      }
  )
) {
  const { experimentId, id, draftKey, spec, balance, disabled, preview, onReload } = props;
  const metrics = useSelectedMetrics(
    spec?.method === 'rate:v1' && spec.metricId ? [spec.metricId] : []
  );
  const rateError = spec && rateAuthoringError(spec, metrics.data);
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
  const built = balance
    ? buildBalanceSpec(balance.draft, [balance.option], balance.closureCatalog)
    : buildSpec(spec);
  const { request } = preview;
  const shown = useWhileCurrent(
    request,
    runId && built.ok ? { runId, spec: built.spec } : null,
    draftKey
  );
  const result = shown.result?.preview;
  const balanceResult = result?.kind === 'balance_response_preview' ? result.result : null;
  const role = balanceResult?.role;
  const catalog = balance?.closureCatalog;
  const speciesNames = balance?.draft.closure?.entries.map((entry) => {
    const code = catalog && closureEntryMetric(closureEntryMetricIds(entry), catalog)?.species;
    return code && catalog ? closureSpeciesName(code, catalog) : undefined;
  });
  const roleLabel = (key: string) => balanceRoleLabel(key, speciesNames);
  const display =
    balance && balanceResult
      ? balanceDisplay(
          {
            ...balanceResult,
            unit: balanceResult.unit,
            basis: balance.option.basis,
            missing_terms: [],
          },
          roleLabel
        )
      : null;
  const roleOutcome =
    display &&
    display.outcome !== 'value' &&
    role &&
    isBalanceRole(role) &&
    balance?.option.roles.some((option) => option.role === role)
      ? {
          role,
          text: `${roleLabel(role)} — ${display.text}${display.detail ? ` · ${display.detail}` : ''}`,
        }
      : null;
  const control = (
    <section aria-label="Preview on a run" className="space-y-3 rounded-md border p-3">
      <h3 className="text-sm font-medium">Preview on a run</h3>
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
        <LoadError
          error={runs.error}
          onRetry={() => {
            setRunId('');
            void runs.refetch();
          }}
        />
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
          {metrics.data.map((metric) => (
            <MetricApprovalLink key={metric.id} code={metric.code} />
          ))}
        </p>
      )}
      {!built.ok && (!balance || run) && (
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
          disabled={disabled || !run || !built.ok || Boolean(rateError) || request.busy}
          onClick={() => {
            if (!run || !built.ok || rateError) return;
            void request.run({ runId: run.id, spec: built.spec }, draftKey);
          }}
        >
          Preview on this run
        </Button>
        {shown.busy && (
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
        {request.busy && request.requested?.owner !== draftKey && (
          <span role="status" className="text-muted-foreground text-sm">
            Another response is being previewed.
          </span>
        )}
      </div>
      {shown.result?.refusal && (
        <p role="alert" className="flex flex-wrap items-center gap-3 text-sm">
          {shown.result.refusal.text}
          {shown.result.refusal.metricCode && (
            <MetricApprovalLink code={shown.result.refusal.metricCode} />
          )}
          {shown.result.refusal.reload && (
            <Button type="button" size="sm" variant="outline" onClick={onReload}>
              Reload responses
            </Button>
          )}
        </p>
      )}
      {balance && balanceResult && (
        <BalancePreviewFacts
          result={balanceResult}
          display={roleOutcome ? null : display}
          unit={balanceResult.unit}
          roleLabel={roleLabel}
        />
      )}
      {result?.kind === 'response_preview' && (
        <section
          aria-label="Preview result"
          className="border-primary space-y-3 rounded-md border-2 p-3"
        >
          <div>
            <h3 className="text-sm font-medium">Preview, not saved</h3>
            <p className="text-muted-foreground text-xs">
              Computed from current data for {run ? runLabel(run) : 'the chosen run'}.
            </p>
          </div>
          <PreviewFacts preview={result} />
          <dl className="text-muted-foreground space-y-1 text-xs break-all">
            <dt>Approved plan registration</dt>
            <dd className="font-mono">{result.plan_registration_id}</dd>
          </dl>
        </section>
      )}
    </section>
  );
  return balance ? (
    <>
      {balance.renderFields(roleOutcome)}
      {control}
    </>
  ) : (
    control
  );
}
