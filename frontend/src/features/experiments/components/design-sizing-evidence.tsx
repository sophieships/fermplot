import type { SizingRead } from '@/lib/api/endpoints/design-planner';
import { countLabel } from '@/lib/count-label';
import { formatMeasurementValue } from '@/lib/format-measurement';
import type { SizedEvidence } from '../hooks/use-planner-adoption';
import { plannerTermLabel, planningContrast } from '../lib/planner-draft';
import {
  type PlannerColumn,
  PlannerTable,
  plannerProbability,
  proposalLabel,
} from './design-planner-table';

type Sheet = NonNullable<SizingRead['intact']['first_found']>;
type Range = SizingRead['intact']['ranges'][number];

export const policyLabels = {
  intact: 'All runs intact',
  any_one_loss: 'Any one run missing',
} as const;

const reasons: Record<Range['status'], string> = {
  insufficient_df: 'Too few runs to estimate residual variance with this model',
  two_levels_only: 'Only two levels available for a factor with a squared term',
  midpoint_unavailable: 'The grid excludes a midpoint required by the catalog layouts',
  no_layout: 'No listed layout fits',
  rank_loss: 'Every eligible catalog layout loses rank after some single-run loss',
  below_target: 'No listed layout met all probability and rank requirements',
  unresolved: 'Numerically unresolved',
  qualified: 'Met all requirements',
  after_first_found: 'Search stopped after the first qualifying count',
  limit_exhausted: 'Unchecked beyond the catalog limit',
};

function inputPercent(value: number) {
  const percentage = value * 100;
  const rounded = Number(percentage.toPrecision(15));
  return `${rounded === 100 ? percentage : rounded}%`;
}

function goalLabel({ goal }: SizingRead['inputs']) {
  switch (goal.kind) {
    case 'precision':
      return `95% CI half-width ≤ ${goal.half_width}`;
    case 'detection':
      return `detect a change of ${goal.change} · two-sided 5% test`;
    case 'equivalence':
      return `90% CI inside ±${goal.margin} · true difference ${goal.true_difference}`;
  }
}

function rangeLabel({ first, last, status }: Range) {
  return `${first === last ? first : `${first}–${last}`} · ${reasons[status]}`;
}

export function SizingQuestion({
  request,
  columns,
  responseLabel,
  catalog: { algorithm_version, count_limit, layouts },
}: {
  request: SizingRead['inputs'];
  columns: PlannerColumn[];
  responseLabel: string;
  catalog: Pick<SizedEvidence, 'algorithm_version' | 'count_limit' | 'layouts'>;
}) {
  const { term, pilot } = request;
  return (
    <div className="space-y-1 wrap-anywhere">
      <div>
        {responseLabel} · {plannerTermLabel(term, columns)} · {goalLabel(request)}
      </div>
      <div>
        {planningContrast(term.join(',')).contrast} Hold all other factors at their midpoints.
      </div>
      <div>
        Target {inputPercent(request.target)} at every residual SD · {request.reserve} reserved for
        confirmation · {request.capacity} total slots
      </div>
      {pilot && (
        <div>
          Independent Gaussian pilot · SD {pilot.sd} · {pilot.df} residual df ·{' '}
          {inputPercent(pilot.confidence)} one-sided upper limit · same residual variance assumed
        </div>
      )}
      <div className="text-xs text-muted-foreground">
        Sizing v{algorithm_version} · One contrast under the stated model with independent Gaussian
        errors and a common SD. No assurance for prediction limits or an optimum.
      </div>
      <div className="text-xs text-muted-foreground">
        Catalog limit {count_limit} runs
        {layouts.length > 0 &&
          ` · ${Array.from(new Set(layouts.map(({ family }) => proposalLabel(family)))).join(', ')}`}
      </div>
    </div>
  );
}

export function CountRanges({ ranges, found }: { ranges: Range[]; found: boolean }) {
  const visible = ranges.filter(({ status }) => !found || status === 'unresolved');
  if (!visible.length) return null;
  return (
    <ul aria-label="Run counts" className="space-y-1 text-xs">
      {visible.map((range) => (
        <li
          key={range.first}
          className={
            range.status === 'unresolved' || range.status === 'limit_exhausted'
              ? 'text-warning'
              : undefined
          }
        >
          {rangeLabel(range)}
        </li>
      ))}
    </ul>
  );
}

function allocation({ layout, count }: Sheet) {
  const base = layout.base_count;
  if (layout.allocation === 'extra_centers')
    return `${base} base runs + ${countLabel(count - base, 'extra center')}`;
  const remainder = count % base;
  return `Balanced · ${base} settings × ${countLabel(Math.floor(count / base), 'run')}${
    remainder ? ` + ${countLabel(remainder, 'extra run')}` : ''
  }`;
}

function ScenarioTable({
  sheet,
  request,
  scenarios,
  title,
}: {
  sheet: Sheet;
  request: SizingRead['inputs'];
  scenarios: SizingRead['scenarios'];
  title: string;
}) {
  const metric = request.goal.kind === 'precision' ? 'probability' : 'power';
  const lossReason =
    sheet.loss_status === 'rank_loss'
      ? 'Rank loss'
      : sheet.loss_status === 'no_residual_df'
        ? 'No residual df'
        : 'Numerically unresolved';
  const sources = { declared: 'Assumed', pilot: 'Pilot', pilot_upper: 'Pilot upper limit' };
  return (
    <PlannerTable
      title={`${title} · contrast by residual SD`}
      headers={[
        'Residual SD',
        `Intact ${metric}`,
        `Worst ${metric} after one loss`,
        'Standard error',
        'Worst standard error after one loss',
      ]}
    >
      {scenarios.map(({ source, sd }, index) => {
        const row = sheet.metrics[index];
        return (
          <tr className="bg-card" key={index}>
            <th scope="row">
              {source === 'pilot_upper' ? formatMeasurementValue(sd) : sd}
              <span className="block text-xs text-muted-foreground">
                {sources[source]}
                {source === 'pilot_upper' &&
                  request.pilot &&
                  ` (${inputPercent(request.pilot.confidence)})`}
              </span>
            </th>
            <td>
              {row.probability === null
                ? 'Numerically unresolved'
                : plannerProbability(row.probability, request.target)}
            </td>
            <td>
              {row.worst_loss_probability === null
                ? lossReason
                : plannerProbability(row.worst_loss_probability, request.target)}
            </td>
            <td>{formatMeasurementValue(row.standard_error)}</td>
            <td>
              {row.worst_loss_standard_error === null
                ? lossReason
                : formatMeasurementValue(row.worst_loss_standard_error)}
            </td>
          </tr>
        );
      })}
    </PlannerTable>
  );
}

export function SizedSheet({
  policy,
  proposal: sheet,
  request,
  scenarios,
}: Pick<SizedEvidence, 'policy' | 'proposal' | 'request' | 'scenarios'>) {
  return (
    <>
      <div>
        {proposalLabel(sheet.layout.family)} · {allocation(sheet)} ·{' '}
        {countLabel(sheet.runs.filter((run) => run.center).length, 'center')} included
      </div>
      <div className="text-xs text-muted-foreground">
        Seed {request.seed} · {request.placement === 'spaced' ? 'Spaced' : 'Random'} center
        placement · Intact df · residual {sheet.residual_df} · pure error {sheet.pure_error_df} ·
        lack of fit {sheet.lack_of_fit_df}
        {sheet.loss_status !== 'rank_loss' && (
          <> · residual after one loss {sheet.residual_df - 1}</>
        )}
      </div>
      <ScenarioTable
        sheet={sheet}
        request={request}
        scenarios={scenarios}
        title={policyLabels[policy]}
      />
    </>
  );
}
