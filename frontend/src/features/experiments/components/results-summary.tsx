'use client';

import dynamic from 'next/dynamic';
import { Label } from '@/components/ui/label';
import { formatMeasurement, NO_VALUE } from '@/lib/format-measurement';
import type { ConditionKind, Factor } from '@/lib/validation/experiment-design.schema';
import type {
  BlockSummary,
  FactorValueSummary,
  PreparedSummary,
  ResponseSummary,
  RunStatistics,
  SummaryRunContext,
  SummaryOptions,
} from '@/lib/validation/study-summary.schema';
import type { FactorUnitLabels } from '../lib/factor-unit-label';
import { designSelectClass } from '../lib/design-utils';
import { OBJECTIVE_LABELS } from '../lib/response-drafts';
import {
  blockLabel,
  EXCLUSION_LABELS,
  exclusionEntries,
  SAMPLE_ROLE_LABELS,
} from '../lib/results-display';

const ResultsSummaryPlot = dynamic(
  () => import('./results-summary-plot').then((module) => module.ResultsSummaryPlot),
  {
    ssr: false,
    loading: () => (
      <p role="status" className="text-muted-foreground text-sm">
        Loading factor plot…
      </p>
    ),
  }
);

function Statistics({ statistics, unit }: { statistics: RunStatistics; unit: string | null }) {
  const value = (input: number | null) =>
    input === null ? NO_VALUE : formatMeasurement(input, unit);
  return (
    <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-sm sm:grid-cols-5">
      <div>
        <dt className="text-muted-foreground text-xs">Runs</dt>
        <dd className="font-mono tabular-nums">{statistics.run_count}</dd>
      </div>
      <div>
        <dt className="text-muted-foreground text-xs">Minimum</dt>
        <dd className="font-mono tabular-nums">{value(statistics.minimum)}</dd>
      </div>
      <div>
        <dt className="text-muted-foreground text-xs">Median</dt>
        <dd className="font-mono tabular-nums">{value(statistics.median)}</dd>
      </div>
      <div>
        <dt className="text-muted-foreground text-xs">Maximum</dt>
        <dd className="font-mono tabular-nums">{value(statistics.maximum)}</dd>
      </div>
      <div>
        <dt className="text-muted-foreground text-xs">Mean</dt>
        <dd className="font-mono tabular-nums">{value(statistics.mean)}</dd>
      </div>
    </dl>
  );
}

function Exclusions({
  exclusions,
  candidateCount,
}: {
  exclusions: ResponseSummary['exclusions'];
  candidateCount: number;
}) {
  const entries = exclusionEntries(exclusions);
  if (!entries.length)
    return (
      <p className="text-muted-foreground text-xs">
        No candidate of {candidateCount} was excluded.
      </p>
    );
  return (
    <ul className="text-muted-foreground flex flex-wrap gap-x-4 gap-y-1 text-xs">
      {entries.map(([reason, count]) => (
        <li key={reason}>
          {EXCLUSION_LABELS[reason]}: {count}
        </li>
      ))}
    </ul>
  );
}

function BlockPanel({ block, unit }: { block: BlockSummary; unit: string | null }) {
  return (
    <section
      aria-label={`Block ${blockLabel(block.block_label)}`}
      className="space-y-2 rounded-md border p-3"
    >
      <h4 className="max-w-full truncate text-sm font-medium" title={blockLabel(block.block_label)}>
        {blockLabel(block.block_label)}
      </h4>
      <Statistics statistics={block.statistics} unit={unit} />
      {block.roles.map((role) => (
        <div key={role.sample_role} className="border-t pt-2">
          <p className="text-xs font-medium">{SAMPLE_ROLE_LABELS[role.sample_role]}</p>
          <Statistics statistics={role.statistics} unit={unit} />
        </div>
      ))}
      {block.range_counts && (
        <p className="text-muted-foreground text-xs">
          Within range {block.range_counts.within} · below {block.range_counts.below} · above{' '}
          {block.range_counts.above}
        </p>
      )}
      <Exclusions exclusions={block.exclusions} candidateCount={block.candidate_count} />
    </section>
  );
}

function FactorGroup({ group, unit }: { group: FactorValueSummary; unit: string | null }) {
  const value = group.value_categorical ?? group.value_numeric ?? 'No authored value';
  return (
    <section aria-label={`Factor value ${value}`} className="space-y-2 rounded-md border p-3">
      <h5 className="text-sm font-medium">
        <span className="block max-w-full truncate" title={`${group.factor_name} ${value}`}>
          {group.factor_name}: {value}
        </span>
        <span className="text-muted-foreground text-xs font-normal">
          {blockLabel(group.block_label)}
          {group.dimensionless && ' · dimensionless'}
        </span>
      </h5>
      <Statistics statistics={group.statistics} unit={unit} />
      {group.roles.map((role) => (
        <div key={role.sample_role} className="border-t pt-2">
          <p className="text-xs font-medium">{SAMPLE_ROLE_LABELS[role.sample_role]}</p>
          <Statistics statistics={role.statistics} unit={unit} />
        </div>
      ))}
    </section>
  );
}

function MemberTable({
  response,
  runs,
  unit,
}: {
  response: ResponseSummary;
  runs: readonly SummaryRunContext[];
  unit: string | null;
}) {
  const ranked = response.members.some((member) => member.rank !== null);
  const shares = (rank: number | null) =>
    rank !== null && response.members.filter((member) => member.rank === rank).length > 1;
  const context = (runId: string) => runs.find((run) => run.id === runId);
  if (!response.members.length)
    return (
      <p className="text-muted-foreground rounded-md border p-4 text-sm">
        No eligible run is on this page.
      </p>
    );
  return (
    <div
      className="overflow-x-auto rounded-md border bg-card"
      role="region"
      aria-label={`Eligible runs for ${response.response.label}`}
      tabIndex={0}
    >
      <table className="w-full min-w-[560px] text-left text-sm">
        <caption className="sr-only">
          Eligible runs with their retained value and, where the objective ranks, a dense rank
        </caption>
        <thead className="text-muted-foreground border-b text-xs">
          <tr>
            <th scope="col" className="px-3 py-2 font-medium">
              Run
            </th>
            <th scope="col" className="px-3 py-2 font-medium">
              Value
            </th>
            {ranked && (
              <>
                <th scope="col" className="px-3 py-2 font-medium">
                  Rank
                </th>
                <th scope="col" className="px-3 py-2 font-medium">
                  Score
                </th>
              </>
            )}
          </tr>
        </thead>
        <tbody className="divide-y">
          {response.members.map((member) => {
            const run = context(member.run_id);
            return (
              <tr key={member.run_id}>
                <th scope="row" className="max-w-56 px-3 py-2 text-left font-medium">
                  <span className="block truncate" title={run?.name ?? member.run_id}>
                    {run?.name ?? member.run_id}
                  </span>
                  {run && (
                    <span className="text-muted-foreground block text-xs">
                      {run.sample_role ? SAMPLE_ROLE_LABELS[run.sample_role] : 'No planned unit'} ·{' '}
                      {blockLabel(run.block_label)}
                      {run.replicate_group ? ` · ${run.replicate_group}` : ''}
                    </span>
                  )}
                </th>
                <td className="px-3 py-2 font-mono tabular-nums">
                  {formatMeasurement(member.value, unit)}
                </td>
                {ranked && (
                  <>
                    <td className="px-3 py-2 font-mono tabular-nums">
                      {member.rank ?? NO_VALUE}
                      {shares(member.rank) && (
                        <span className="text-muted-foreground ml-2 font-sans text-xs">tied</span>
                      )}
                    </td>
                    <td className="px-3 py-2 font-mono tabular-nums">{member.score ?? NO_VALUE}</td>
                  </>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function ResponsePanel({
  response,
  runs,
  options,
  factorUnits,
}: {
  response: ResponseSummary;
  runs: readonly SummaryRunContext[];
  options: SummaryOptions;
  factorUnits: FactorUnitLabels;
}) {
  const unit = response.output_unit?.symbol ?? null;
  const objective = response.response;
  return (
    <section
      aria-label={`Summary of ${objective.label}`}
      className="min-w-0 space-y-3 rounded-md border p-4"
    >
      <header className="space-y-1">
        <h3 className="max-w-full truncate text-base font-medium" title={objective.label}>
          {objective.label}
          {objective.is_primary && (
            <span className="ml-2 rounded border px-1.5 text-xs font-normal">Primary</span>
          )}
        </h3>
        <p className="text-muted-foreground text-sm">
          {OBJECTIVE_LABELS[objective.objective]}
          {objective.objective === 'target' && objective.target_value
            ? ` ${objective.target_value}`
            : ''}
          {objective.objective === 'within_range'
            ? ` ${objective.range_low} to ${objective.range_high}`
            : ''}
          {unit ? ` · ${unit}` : ''} · {response.eligible_count} eligible of{' '}
          {response.candidate_count} candidates
        </p>
        {objective.objective === 'descriptive' && (
          <p className="text-muted-foreground text-xs">A descriptive response is not ranked.</p>
        )}
        {objective.objective === 'within_range' && (
          <p className="text-muted-foreground text-xs">
            A within-range response counts membership; it names no best run.
          </p>
        )}
      </header>
      <Exclusions exclusions={response.exclusions} candidateCount={response.candidate_count} />
      {response.plot ? (
        <ResultsSummaryPlot
          response={response}
          runs={runs}
          options={options}
          factorUnits={factorUnits}
        />
      ) : (
        <p className="text-muted-foreground text-xs">
          {options.factor_id
            ? 'This summary has no retained plot projection.'
            : 'Select a factor to plot individual run values.'}
        </p>
      )}
      <div className="grid gap-3 lg:grid-cols-2">
        {response.blocks.map((block) => (
          <BlockPanel key={blockLabel(block.block_label)} block={block} unit={unit} />
        ))}
      </div>
      {response.factor && (
        <section aria-label="Factor groups" className="space-y-2">
          <h4 className="text-sm font-medium">
            Groups by {response.factor.condition_kind} condition ·{' '}
            {response.factor.missing_condition_count} eligible runs have no{' '}
            {response.factor.condition_kind} value
          </h4>
          <div className="grid gap-3 lg:grid-cols-2">
            {response.factor.groups.map((group) => (
              <FactorGroup
                key={`${group.block_label ?? ''}:${group.factor_version_id}:${group.value_categorical ?? group.value_numeric ?? ''}`}
                group={group}
                unit={unit}
              />
            ))}
          </div>
        </section>
      )}
      <MemberTable response={response} runs={runs} unit={unit} />
    </section>
  );
}

export function SummaryFactorControls({
  factors,
  factorId,
  secondFactorId,
  onSecondFactorChange,
  conditionKind,
  disabled,
  onChange,
}: {
  factors: readonly Factor[];
  factorId: string;
  secondFactorId: string;
  onSecondFactorChange: (factorId: string) => void;
  conditionKind: ConditionKind;
  disabled: boolean;
  onChange: (factorId: string, conditionKind: ConditionKind) => void;
}) {
  return (
    <div className="flex flex-wrap items-end gap-3">
      <div className="space-y-1">
        <Label htmlFor="summary-factor">Group by factor</Label>
        <select
          id="summary-factor"
          className={`${designSelectClass} w-auto`}
          value={factorId}
          disabled={disabled}
          onChange={(event) => onChange(event.target.value, conditionKind)}
        >
          <option value="">No factor grouping</option>
          {factors.map((factor) => (
            <option key={factor.id} value={factor.id}>
              {factor.name}
            </option>
          ))}
        </select>
      </div>
      <div className="space-y-1">
        <Label htmlFor="summary-condition-kind">Condition values</Label>
        <select
          id="summary-condition-kind"
          className={`${designSelectClass} w-auto`}
          value={conditionKind}
          disabled={disabled || !factorId}
          onChange={(event) => onChange(factorId, event.target.value as ConditionKind)}
        >
          <option value="planned">Planned</option>
          <option value="recorded">Recorded</option>
        </select>
      </div>
      <div className="space-y-1">
        <Label htmlFor="summary-second-factor">Colour by second factor</Label>
        <select
          id="summary-second-factor"
          className={`${designSelectClass} w-auto`}
          value={secondFactorId}
          disabled={disabled || !factorId}
          onChange={(event) => onSecondFactorChange(event.target.value)}
        >
          <option value="">No second factor</option>
          {factors
            .filter((factor) => factor.id !== factorId)
            .map((factor) => (
              <option key={factor.id} value={factor.id}>
                {factor.name}
              </option>
            ))}
        </select>
      </div>
      <p className="text-muted-foreground max-w-md text-xs">
        A missing recorded value stays missing. It never falls back to the planned value.
      </p>
    </div>
  );
}

export function SummaryView({
  summary,
  factorUnits = {},
}: {
  summary: PreparedSummary;
  factorUnits?: FactorUnitLabels;
}) {
  return (
    <div className="min-w-0 space-y-4">
      <p className="text-muted-foreground text-sm">
        Every statistic below describes the recorded eligible runs of this study. None of it is a
        causal or statistical claim.
      </p>
      {summary.responses.length ? (
        summary.responses.map((response) => (
          <ResponsePanel
            key={response.response.id}
            response={response}
            runs={summary.runs}
            options={summary.options}
            factorUnits={factorUnits}
          />
        ))
      ) : (
        <p className="text-muted-foreground rounded-md border p-6 text-sm">
          No response is selected for this summary.
        </p>
      )}
    </div>
  );
}
