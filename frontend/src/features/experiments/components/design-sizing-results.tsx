import type { SizingRead } from '@/lib/api/endpoints/design-planner';
import type { DesignCatalogUnit, Factor } from '@/lib/api/endpoints/experiment-design';
import { countLabel } from '@/lib/count-label';
import { formatMeasurementValue } from '@/lib/format-measurement';
import type { PlanResponse } from '../lib/analysis-plan-display';
import { plannerResponseLabel, plannerTermLabel } from '../lib/planner-draft';
import {
  OrderedSettings,
  PlannerTable,
  plannerProbability,
  proposalLabel,
} from './design-planner-table';

type Sheet = NonNullable<SizingRead['intact']['first_found']>;
type Range = SizingRead['intact']['ranges'][number];
type Settings = { factors: Factor[]; units: DesignCatalogUnit[] };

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

const questions = [
  ['intact', 'All runs intact'],
  ['any_one_loss', 'Any one run missing'],
] as const;

function resultLabel(title: string, sheet: Sheet | null) {
  const outcome = sheet
    ? `First found · ${countLabel(sheet.count, 'run')}`
    : 'No qualifying count found';
  return `${title} · ${outcome}`;
}

export function SizingAnnouncement({ sizing }: { sizing?: SizingRead }) {
  return (
    <div role="status" className="sr-only">
      {sizing && (
        <>
          Results for the listed layouts.{' '}
          {questions.map(([key, title]) => resultLabel(title, sizing[key].first_found)).join('. ')}
        </>
      )}
    </div>
  );
}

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
  sizing,
  title,
}: {
  sheet: Sheet;
  sizing: SizingRead;
  title: string;
}) {
  const metric = sizing.inputs.goal.kind === 'precision' ? 'probability' : 'power';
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
      {sizing.scenarios.map(({ source, sd }, index) => {
        const row = sheet.metrics[index];
        return (
          <tr className="bg-card" key={index}>
            <th scope="row">
              {formatMeasurementValue(sd)}
              <span className="block text-xs text-muted-foreground">
                {sources[source]}
                {source === 'pilot_upper' &&
                  sizing.inputs.pilot &&
                  ` (${inputPercent(sizing.inputs.pilot.confidence)})`}
              </span>
            </th>
            <td>
              {row.probability === null
                ? 'Numerically unresolved'
                : plannerProbability(row.probability, sizing.inputs.target)}
            </td>
            <td>
              {row.worst_loss_probability === null
                ? lossReason
                : plannerProbability(row.worst_loss_probability, sizing.inputs.target)}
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

function SearchResult({
  title,
  result: { first_found: sheet, ranges },
  sizing,
  factors,
  units,
}: Settings & { title: string; result: SizingRead['intact']; sizing: SizingRead }) {
  const visible = ranges.filter(({ status }) => !sheet || status === 'unresolved');
  return (
    <section aria-label={title} className="min-w-0 space-y-2 border-t pt-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h5 className="font-medium">{resultLabel(title, sheet)}</h5>
        {sheet && <span>Would leave {countLabel(sheet.remaining_capacity, 'slot')}</span>}
      </div>
      {visible.length > 0 && (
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
      )}
      {sheet && (
        <>
          <div>
            {proposalLabel(sheet.layout.family)} · {allocation(sheet)} ·{' '}
            {countLabel(sheet.runs.filter((run) => run.center).length, 'center')} included
          </div>
          <div className="text-xs text-muted-foreground">
            Intact df · residual {sheet.residual_df} · pure error {sheet.pure_error_df} · lack of
            fit {sheet.lack_of_fit_df}
            {sheet.loss_status !== 'rank_loss' && (
              <> · residual after one loss {sheet.residual_df - 1}</>
            )}
          </div>
          <ScenarioTable sheet={sheet} sizing={sizing} title={title} />
          <details className="space-y-2">
            <summary className="cursor-pointer rounded py-1 font-medium focus-visible:outline-2 focus-visible:outline-ring">
              Ordered settings · {title}
            </summary>
            <OrderedSettings
              title={`Ordered settings · ${title}`}
              runs={sheet.runs}
              factors={factors}
              units={units}
            />
          </details>
        </>
      )}
    </section>
  );
}

export function SizingResults({
  sizing,
  response,
  ...settings
}: Settings & { sizing: SizingRead; response?: PlanResponse }) {
  const { inputs, layouts } = sizing;
  return (
    <section aria-label="Run counts" className="min-w-0 space-y-3 border-t pt-4 tabular-nums">
      <h4 className="font-medium">First qualifying counts among searched layouts</h4>
      <div className="wrap-anywhere">
        {plannerResponseLabel(response, inputs.analysis_scale)} ·{' '}
        {plannerTermLabel(inputs.term, settings.factors)} · {goalLabel(inputs)}
      </div>
      <div>
        Target {inputPercent(inputs.target)} at every residual SD · {inputs.reserve} reserved for
        confirmation · {inputs.capacity} total slots
      </div>
      <div className="text-xs text-muted-foreground">
        Catalog limit {sizing.count_limit} runs
        {layouts.length > 0 &&
          ` · ${Array.from(new Set(layouts.map(({ family }) => proposalLabel(family)))).join(', ')}`}
      </div>
      {questions.map(([key, title]) => (
        <SearchResult key={key} title={title} result={sizing[key]} sizing={sizing} {...settings} />
      ))}
    </section>
  );
}
