import { useQuery } from '@tanstack/react-query';
import { useRef, useState } from 'react';
import { ChoiceDetails } from '@/components/choice-details';
import { FieldList } from '@/components/field-list';
import { LoadError } from '@/components/load-error';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet';
import { useAnalysisChoices } from '@/hooks/use-analysis-choices';
import {
  experimentResponsesAPI,
  type ResponseFieldChange,
  type ResponseHistoryEntry,
} from '@/lib/api/endpoints/experiment-responses';
import { isAccessRefusal, isAPIError } from '@/lib/api/errors';
import { formatTimestamp } from '@/lib/format-timestamp';
import {
  balanceDisplay,
  FRESHNESS_REASON_LABELS,
  scalarDisplay,
  valueChangeDetail,
} from '@/lib/results-display';
import { humanizeCode } from '@/lib/status';
import { useCurrentUser } from '@/providers/auth-provider';
import { designSelectClass } from '../lib/design-utils';
import { previewWindowSummary } from '../lib/preview-display';
import { RateEvidence } from './rate-evidence';

export type ResponseHistoryTarget = {
  runId: string;
  runName: string;
  responseId: string;
  responseLabel: string;
  originalExecutionId?: string | null;
  reviewedExecutionId?: string | null;
};

function publicationLabel({ publication }: ResponseHistoryEntry): string {
  if (publication === null) return '';
  if (!publication.freshness_reasons.length) return ' · Current';
  return ` · Published · stale: ${publication.freshness_reasons.map((code) => (Object.hasOwn(FRESHNESS_REASON_LABELS, code) ? FRESHNESS_REASON_LABELS[code] : 'unknown reason')).join(', ')}`;
}

function executionLabel(entry: ResponseHistoryEntry, markers: Map<string, string>): string {
  const science = entry.science;
  const display =
    'output_unit' in science
      ? scalarDisplay(science.scalar, {
          symbol: science.output_unit?.symbol ?? null,
          dimensionless: science.spec.output.dimensionless,
        })
      : balanceDisplay(science.scalar);
  const label = markers.get(entry.analysis_run_id);
  return `${label ? label + ' · ' : ''}${display.text}${display.detail ? ` · ${display.detail}` : ''} · ${formatTimestamp(entry.created_at)}${publicationLabel(entry)}`;
}

function changeLabel(path: string): string {
  const labels: Array<[string, string]> = [
    ['/science/input_evidence/digest', 'Retained input evidence changed'],
    ['/science/input_evidence/observation_count', 'Retained observations'],
    ['/science/input_evidence/provenance_count', 'Retained provenance records'],
    ['/science/scalar/value', 'Value'],
    ['/science/scalar/outcome', 'Outcome'],
    ['/science/scalar/reason', 'Outcome reason'],
    ['/science/scalar/accounting/quality_excluded', 'Quality exclusions'],
    ['/science/scalar/accounting/missing_value', 'Missing observations'],
    ['/science/scalar/accounting/untimed', 'Untimed observations'],
    ['/science/scalar/accounting/outside_window', 'Observations outside the window'],
    ['/science/scalar/accounting/non_finite', 'Non-finite observations'],
    ['/science/scalar/fit', 'Rate fit evidence'],
    ['/science/rate', 'Reviewed rate relationship and input basis'],
    ['/science/scalar/accounting/nonpositive', 'Nonpositive exclusions'],
    ['/science/scalar/accounting/included', 'Included observations'],
    ['/science/scalar/origin_ids', 'Observation origins'],
    ['/science/scalar/time_hours', 'Result time (hours)'],
    ['/science/scalar/event_time_hours', 'Event time (hours)'],
    ['/science/scalar/distance_hours', 'Distance from event (hours)'],
    ['/science/scalar/tie_count', 'Tied observations'],
    ['/science/scalar/implementation_digest', 'Evaluator implementation'],
    ['/science/output_unit_reason', 'Output unit availability'],
    ['/science/output_unit', 'Output unit'],
    ['/science/units', 'Unit conversion evidence'],
    ['/science/selected_count', 'Selected observations'],
    ['/science/resolver_exclusions', 'Input exclusions'],
    ['/science/window/evidence', 'Window evidence'],
    ['/science/window/start_hours', 'Window start (hours)'],
    ['/science/window/end_hours', 'Window end (hours)'],
    ['/science/window/event_hours', 'Window event time (hours)'],
    ['/science/window', 'Resolved window'],
    ['/science/run_origin', 'Run time origin'],
    ['/science/acquisition', 'Acquisition evidence'],
    ['/science/eligible_acquisition_count', 'Eligible acquisitions'],
    ['/science/metric', 'Metric identity'],
    ['/science/choices', 'Choices'],
    ['/science/spec/output/dimensionless', 'Dimensionless output'],
    ['/science/spec', 'Response definition'],
    ['/dependencies/run_data_revision', 'Run data version'],
    ['/dependencies/catalogue_epoch', 'Unit catalog revision'],
    ['/dependencies/plan', 'Approved plan identity'],
    ['/dependencies/evaluator_implementation_digest', 'Evaluator implementation'],
    ['/dependencies/resolver_implementation_digest', 'Input resolver implementation'],
    ['/metadata/runtime_python', 'Python runtime'],
    ['/metadata/runtime_implementation', 'Runtime implementation'],
    ['/metadata/release', 'Release'],
  ];
  const match = labels.find(([prefix]) => path.startsWith(prefix));
  const rest = path
    .slice(match?.[0].length ?? 0)
    .split('/')
    .filter(Boolean)
    .map((segment) => (/^\d+$/.test(segment) ? `#${Number(segment) + 1}` : humanizeCode(segment)));
  return [match?.[1] ?? 'Retained evidence', ...rest].join(' › ');
}

function Changes({ changes, empty }: { changes: ResponseFieldChange[]; empty: string }) {
  return changes.length ? (
    <ul className="space-y-3">
      {changes.map((change) => (
        <li key={change.path} className="min-w-0 rounded-md border p-3">
          <p className="mb-2 text-sm font-medium">{changeLabel(change.path)}</p>
          <dl className="grid min-w-0 gap-3 sm:grid-cols-2">
            {(['before', 'after'] as const).map((side) => (
              <div key={side} className="min-w-0">
                <dt className="text-muted-foreground mb-1 text-xs">
                  {side === 'before' ? 'Before' : 'After'}
                </dt>
                <dd>
                  <FieldList value={change[side]} />
                </dd>
              </div>
            ))}
          </dl>
        </li>
      ))}
    </ul>
  ) : (
    <p className="text-muted-foreground text-sm">{empty}</p>
  );
}

export function ResponseHistory({
  experimentId,
  target,
  onClose,
}: {
  experimentId: string;
  target: ResponseHistoryTarget;
  onClose: () => void;
}) {
  const { scopeKey } = useCurrentUser();
  const trigger = useRef(typeof document === 'undefined' ? null : document.activeElement);
  const [offset, setOffset] = useState(0);
  const [pinnedEntries, setPinnedEntries] = useState<ResponseHistoryEntry[]>([]);
  const [chosen, setChosen] = useState<{ from: string; to: string } | null>(null);
  const history = useQuery({
    queryKey: [
      'experiment',
      scopeKey,
      experimentId,
      'response-history',
      target.responseId,
      target.runId,
      offset,
    ],
    queryFn: ({ signal }) =>
      experimentResponsesAPI.history(experimentId, target.responseId, target.runId, offset, {
        signal,
      }),
    retry: false,
    staleTime: 0,
    gcTime: 0,
  });
  const entries = history.data?.entries ?? [];
  const register = useAnalysisChoices(
    entries.some(({ science }) => 'choices' in science && Boolean(science.choices?.length))
  );
  const choices = [
    ...new Map(
      [...pinnedEntries, ...entries].map((entry) => [entry.analysis_run_id, entry])
    ).values(),
  ];
  const reviewedId = target.reviewedExecutionId;
  const originalId = target.originalExecutionId ?? reviewedId;
  const markers = new Map<string, string>();
  if (originalId) markers.set(originalId, 'Original');
  if (reviewedId) markers.set(reviewedId, 'Reviewed');
  const known = (id?: string | null) =>
    choices.find((entry) => entry.analysis_run_id === id)?.analysis_run_id ?? '';
  const latest = offset === 0 ? entries[0] : pinnedEntries[0];
  const after = reviewedId && reviewedId !== originalId ? reviewedId : latest?.analysis_run_id;
  const before = originalId && originalId !== after ? originalId : entries[1]?.analysis_run_id;
  const to = chosen?.to ?? known(after);
  const from = chosen?.from ?? known(before);
  function pin(pair: { from: string; to: string }) {
    setPinnedEntries(
      choices.filter(
        (entry) => entry.analysis_run_id === pair.from || entry.analysis_run_id === pair.to
      )
    );
    if (pair.from && pair.to) setChosen(pair);
  }
  function page(nextOffset: number) {
    pin({ from, to });
    setOffset(nextOffset);
  }
  const diff = useQuery({
    queryKey: [
      'experiment',
      scopeKey,
      experimentId,
      'response-diff',
      target.responseId,
      target.runId,
      from,
      to,
    ],
    queryFn: ({ signal }) =>
      experimentResponsesAPI.diff(experimentId, target.responseId, target.runId, from, to, {
        signal,
      }),
    enabled: Boolean(from && to && from !== to && !history.error),
    retry: false,
    staleTime: 0,
    gcTime: 0,
  });
  const refused = isAccessRefusal(history.error) || isAccessRefusal(diff.error);
  const error = history.error ?? diff.error;
  const retry = () => {
    void history.refetch();
    if (from && to && from !== to) void diff.refetch();
  };
  return (
    <Sheet
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <SheetContent
        className="data-[side=right]:w-full data-[side=right]:sm:max-w-2xl"
        onCloseAutoFocus={(event) => {
          event.preventDefault();
          if (trigger.current instanceof HTMLElement) trigger.current.focus();
        }}
      >
        <SheetHeader reserveCloseSpace>
          <SheetTitle>Response history</SheetTitle>
          <SheetDescription>
            {target.runName} · {target.responseLabel}
          </SheetDescription>
        </SheetHeader>
        <div className="min-h-0 min-w-0 flex-1 space-y-5 overflow-y-auto px-4 pb-6">
          {refused ? (
            <Alert variant="error">
              <AlertDescription>This response history is unavailable.</AlertDescription>
            </Alert>
          ) : isAPIError(error) && error.status === 413 ? (
            <Alert variant="error">
              <AlertDescription>
                This history selection is too large to read. Choose another page or a smaller
                comparison.
                <Button variant="outline" size="sm" className="mt-2" onClick={retry}>
                  Retry
                </Button>
              </AlertDescription>
            </Alert>
          ) : (
            error && <LoadError error={error} onRetry={retry} />
          )}
          {!refused && (
            <>
              {history.isPending ? (
                <p role="status" className="text-sm">
                  Loading history…
                </p>
              ) : (
                history.data && (
                  <>
                    <p className="text-muted-foreground text-sm">
                      {reviewedId && 'Live history · '}
                      {history.data.total} retained executions
                    </p>
                    {Array.from(markers, ([id, label]) =>
                      entries.some((entry) => entry.analysis_run_id === id) ? null : (
                        <p key={id} role="status" className="text-sm break-all">
                          {label} execution {id} is not on this page.
                        </p>
                      )
                    )}
                    {!entries.length && (
                      <p className="text-sm">No successful execution has been retained.</p>
                    )}
                    <ol className="space-y-2">
                      {entries.map((entry) => (
                        <li key={entry.analysis_run_id} className="rounded-md border p-3 text-sm">
                          <p>{executionLabel(entry, markers)}</p>
                          {entry.value_change && (
                            <p className="text-muted-foreground mt-1 text-xs">
                              Changed · {valueChangeDetail(entry.value_change)}
                            </p>
                          )}
                          <p className="text-muted-foreground mt-1 font-mono text-xs break-all">
                            Execution {entry.analysis_run_id}
                          </p>
                          {entry.metadata.release && (
                            <p className="text-muted-foreground font-mono text-xs break-all">
                              Release {entry.metadata.release}
                            </p>
                          )}
                          {'choices' in entry.science && entry.science.choices && (
                            <div className="mt-2">
                              <ChoiceDetails
                                choices={entry.science.choices}
                                register={register.data}
                              />
                            </div>
                          )}
                          <details className="mt-2">
                            <summary className="cursor-pointer text-xs">
                              Retained scientific evidence
                            </summary>
                            {'window' in entry.science && (
                              <div className="mt-2">
                                <RateEvidence
                                  scalar={entry.science.scalar}
                                  rate={entry.science.rate}
                                  units={entry.science.units}
                                  interval={entry.rate_interval}
                                />
                                {entry.science.scalar.method === 'rate:v1' && (
                                  <p className="mt-2 text-sm">
                                    Resolved window: {previewWindowSummary(entry.science.window)}
                                  </p>
                                )}
                                {entry.science.resolver_exclusions.log_unit_incompatible !==
                                  undefined && (
                                  <p className="mt-2 text-sm">
                                    Excluded — unit incompatible with natural log:{' '}
                                    {entry.science.resolver_exclusions.log_unit_incompatible}
                                  </p>
                                )}
                              </div>
                            )}
                            {entry.science.scalar.method === 'growth_rate_on_amounts:v1' &&
                              entry.rate_interval && (
                                <div className="mt-2">
                                  <FieldList value={{ rate_interval: entry.rate_interval }} />
                                </div>
                              )}
                            <div className="mt-3">
                              <FieldList
                                value={Object.fromEntries(
                                  Object.entries(entry.science).filter(([key]) => key !== 'choices')
                                )}
                              />
                            </div>
                          </details>
                        </li>
                      ))}
                    </ol>
                    <div className="flex flex-wrap items-center gap-3">
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={offset === 0 || history.isFetching}
                        onClick={() => {
                          page(Math.max(0, offset - 20));
                        }}
                      >
                        Newer executions
                      </Button>
                      <span className="text-muted-foreground text-xs">
                        {entries.length ? offset + 1 : 0}–{offset + entries.length} of{' '}
                        {history.data.total}
                      </span>
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={
                          offset + entries.length >= history.data.total || history.isFetching
                        }
                        onClick={() => {
                          page(offset + 20);
                        }}
                      >
                        Older executions
                      </Button>
                    </div>
                  </>
                )
              )}
              {choices.length > 1 && from && to && (
                <section aria-label="Compare executions" className="space-y-4 border-t pt-4">
                  <h3 className="text-sm font-medium">Compare exact results</h3>
                  <div className="grid gap-3 sm:grid-cols-2">
                    {(['from', 'to'] as const).map((side) => (
                      <label key={side} className="min-w-0 space-y-1 text-sm">
                        <span>{side === 'from' ? 'Before execution' : 'After execution'}</span>
                        <select
                          className={`${designSelectClass} w-full min-w-0`}
                          value={side === 'from' ? from : to}
                          onChange={(event) => pin({ from, to, [side]: event.target.value })}
                        >
                          {choices.map((entry) => (
                            <option key={entry.analysis_run_id} value={entry.analysis_run_id}>
                              {executionLabel(entry, markers)}
                            </option>
                          ))}
                        </select>
                      </label>
                    ))}
                  </div>
                  {from === to ? (
                    <p className="text-sm">Choose two different executions.</p>
                  ) : diff.isPending ? (
                    <p role="status" className="text-sm">
                      Comparing retained evidence…
                    </p>
                  ) : (
                    diff.data &&
                    !diff.error && (
                      <>
                        <div role="status" className="rounded-md border p-3 text-sm font-medium">
                          {diff.data.scientific_changed
                            ? 'Scientific result or evidence changed'
                            : 'Scientific result and evidence unchanged'}
                        </div>
                        <Changes
                          changes={diff.data.scientific_changes}
                          empty="No scientific fields changed."
                        />
                        <details className="rounded-md border p-3">
                          <summary className="cursor-pointer text-sm font-medium">
                            Execution metadata ({diff.data.metadata_changes.length} changes)
                          </summary>
                          <div className="mt-3">
                            <Changes
                              changes={diff.data.metadata_changes}
                              empty="No execution metadata changed."
                            />
                          </div>
                        </details>
                      </>
                    )
                  )}
                </section>
              )}
            </>
          )}
        </div>
      </SheetContent>
    </Sheet>
  );
}
