import { type ReactNode, useId, useState } from 'react';
import type {
  DesignProposalPreview,
  DesignProposalRequest,
} from '@/lib/api/endpoints/design-planner';
import type { DesignCatalogUnit, Factor } from '@/lib/api/endpoints/experiment-design';
import { countLabel } from '@/lib/count-label';
import { formatMeasurementValue } from '@/lib/format-measurement';
import { humanizeCode } from '@/lib/status';
import { factorUnitLabel } from '../lib/design-utils';
import { percent } from '../lib/effects-display';
import { plannerTermLabel, planningContrast } from '../lib/planner-draft';

type Proposal = DesignProposalPreview['proposals'][number];
type Metrics = NonNullable<Proposal['metrics']>;

const designs: Record<string, string> = {
  full_factorial: 'Full factorial',
  plackett_burman: 'Plackett–Burman',
  definitive_screening: 'Definitive screening',
  face_centered_ccd: 'Face-centered composite',
  box_behnken: 'Box–Behnken',
  targeted: 'Targeted search',
  d_optimal: 'D-optimal search',
  i_optimal: 'I-optimal search',
};

function proposalLabel(key: string) {
  return Object.hasOwn(designs, key) ? designs[key] : humanizeCode(key);
}

function PlannerTable({
  title,
  headers,
  children,
}: {
  title: string;
  headers: string[];
  children: ReactNode;
}) {
  return (
    <div
      className="max-h-96 overflow-auto rounded-md border bg-card focus-visible:ring-2 focus-visible:ring-ring"
      role="region"
      aria-label={title}
      tabIndex={0}
    >
      <table
        aria-label={title}
        className="w-full text-left text-sm tabular-nums [&_:is(td,th)]:px-2 @min-[44rem]:[&_:is(td,th)]:px-3 [&_:is(td,th)]:py-2 [&_th]:font-medium [&_th:first-child]:sticky [&_th:first-child]:left-0 [&_th:first-child]:bg-inherit"
      >
        <thead className="sticky top-0 z-10 border-b bg-muted text-xs text-muted-foreground">
          <tr className="bg-muted">
            {headers.map((header, index) => (
              <th
                key={index}
                scope="col"
                className="min-w-14 max-w-64 break-words @min-[44rem]:min-w-20 [&:nth-child(n+6)]:min-w-24"
              >
                {header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y">{children}</tbody>
      </table>
    </div>
  );
}

function PowerCells({ metrics }: { metrics: Metrics | null }) {
  if (!metrics) return <td colSpan={7}>Scores unavailable</td>;
  const {
    rank,
    columns,
    residual_df,
    estimable,
    power,
    worst_loss_estimable,
    worst_loss_full_rank,
    worst_loss_power,
  } = metrics;
  return (
    <>
      <td className="font-medium">
        {power !== null
          ? percent(power)
          : !estimable
            ? 'Not estimable'
            : residual_df === 0
              ? 'No residual df'
              : 'Unavailable'}
      </td>
      <td>
        {worst_loss_power !== null
          ? percent(worst_loss_power)
          : !worst_loss_estimable
            ? 'Not estimable'
            : !worst_loss_full_rank
              ? 'Rank deficient'
              : residual_df <= 1
                ? 'No residual df'
                : 'Unavailable'}
      </td>
      <td>
        {rank} / {columns}
        {rank < columns && <span className="block text-xs text-warning">Rank deficient</span>}
      </td>
      <td>{residual_df}</td>
      <td>{estimable ? 'Yes' : 'No'}</td>
      <td className="border-l">{worst_loss_estimable ? 'Yes' : 'No'}</td>
      <td>{worst_loss_full_rank ? 'Yes' : 'No'}</td>
    </>
  );
}

function efficiencyBound(value: number) {
  // Multiplying a binary64 bound by 1000 can round up across a decimal boundary.
  const scale = 2 ** 64;
  const tenths = (BigInt(Math.floor(value * scale)) * BigInt(1000)) / BigInt(scale);
  return `≥ ${Number(tenths) / 10}%`;
}

function measure(value: number | null) {
  return value === null ? 'Unavailable' : formatMeasurementValue(value);
}

function ComparisonDetails({
  proposals,
  quadratic,
  responseLabel,
}: {
  proposals: Proposal[];
  quadratic: boolean;
  responseLabel: string;
}) {
  const shared = proposals.find(({ efficiency }) => efficiency)?.efficiency;
  const summary =
    'cursor-pointer rounded py-1 font-medium focus-visible:outline-2 focus-visible:outline-ring';
  return (
    <>
      <details className="space-y-2">
        <summary className={summary}>Coefficient and mean-response precision</summary>
        <div className="text-muted-foreground text-xs wrap-anywhere">
          Standard errors (SE) · {responseLabel}. Fitted means exclude future run noise. The
          prediction grid gives equal weight to the corners
          {quadratic ? ', center and distinct axial points' : ' and center'}, even between
          increments.
        </div>
        <PlannerTable
          title="Standard errors"
          headers={[
            'Design',
            'Target coefficient SE',
            'Center SE',
            'Grid mean SE',
            'Median SE',
            '90th percentile SE',
            'Worst SE',
          ]}
        >
          {proposals.map(({ key, metrics: m }) => (
            <tr key={key} className="bg-card">
              <th scope="row">{proposalLabel(key)}</th>
              {m ? (
                <>
                  <td>{m.estimable ? measure(m.standard_error) : 'Not estimable'}</td>
                  <td>{measure(m.center_prediction_se)}</td>
                  <td>{measure(m.mean_prediction_se)}</td>
                  <td>{measure(m.median_prediction_se)}</td>
                  <td>{measure(m.p90_prediction_se)}</td>
                  <td>{measure(m.worst_prediction_se)}</td>
                </>
              ) : (
                <td colSpan={6}>Scores unavailable</td>
              )}
            </tr>
          ))}
        </PlannerTable>
        <PlannerTable
          title="Confounding and omitted interactions"
          headers={[
            'Design',
            'Max factor VIF',
            'Confounded terms',
            'Exact aliases',
            'Strongest omitted pair',
            'Max target shift per unit omitted coefficient',
          ]}
        >
          {proposals.map(({ key, metrics: m }) => (
            <tr key={key} className="bg-card">
              <th scope="row">{proposalLabel(key)}</th>
              {m ? (
                <>
                  <td>{measure(m.max_vif)}</td>
                  <td>{m.confounded_terms.join(', ') || 'None'}</td>
                  {m.max_alias_shift === null ? (
                    <td colSpan={3}>{m.rank < m.columns ? 'Unavailable' : 'No omitted pairs'}</td>
                  ) : (
                    <>
                      <td>{m.exact_alias_count}</td>
                      <td>{m.strongest_alias ?? 'None'}</td>
                      <td>{measure(m.max_alias_shift)}</td>
                    </>
                  )}
                </>
              ) : (
                <td colSpan={5}>Scores unavailable</td>
              )}
            </tr>
          ))}
        </PlannerTable>
      </details>
      <details className="space-y-2">
        <summary className={summary}>Efficiency lower bounds</summary>
        {shared && (
          <div className="text-xs text-muted-foreground">
            Shared pool of {shared.pool_size} settings from the{' '}
            {shared.pool === 'corners' ? 'corners' : 'quadratic grid'} and all proposed non-center
            settings. {countLabel(shared.fixed_count, 'center')} fixed ·{' '}
            {countLabel(shared.added_count, 'run')} to allocate. Lower bounds alone cannot rank
            designs.
          </div>
        )}
        <PlannerTable
          title="Efficiency lower bounds"
          headers={[
            'Design',
            'Target precision (c)',
            'Overall precision (D)',
            'Mean prediction precision (I)',
          ]}
        >
          {proposals.map(({ key, efficiency: bound }) => (
            <tr key={key} className="bg-card">
              <th scope="row">{proposalLabel(key)}</th>
              {bound ? (
                <>
                  <td>{efficiencyBound(bound.c_efficiency_lower_bound)}</td>
                  <td>{efficiencyBound(bound.d_efficiency_lower_bound)}</td>
                  <td>{efficiencyBound(bound.i_efficiency_lower_bound)}</td>
                </>
              ) : (
                <td colSpan={3}>Bounds unavailable</td>
              )}
            </tr>
          ))}
        </PlannerTable>
      </details>
    </>
  );
}

export function PlannerResults({
  preview,
  request,
  responseLabel,
  factors,
  units,
}: {
  preview: DesignProposalPreview;
  request: DesignProposalRequest;
  responseLabel: string;
  factors: Factor[];
  units: DesignCatalogUnit[];
}) {
  const group = useId();
  const { proposals, remaining_capacity } = preview;
  const [selected, setSelected] = useState(proposals[0]?.key);
  const sheet = proposals.find(({ key }) => key === selected);
  const target = plannerTermLabel(request.term, factors);
  const contrast = planningContrast(request.term.join(','));
  const warnings = new Map<string, string[]>();
  for (const proposal of proposals) {
    for (const warning of proposal.warnings)
      warnings.set(warning, [...(warnings.get(warning) ?? []), proposalLabel(proposal.key)]);
  }
  return (
    <section aria-label="Design comparison" className="min-w-0 space-y-3 border-t pt-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2" aria-live="polite">
        <h4 className="font-medium">
          {countLabel(proposals.length, 'design')} · {request.count} runs each
        </h4>
        <span className="text-sm tabular-nums">
          {countLabel(request.centers ?? 0, 'center')} included · {request.reserve} reserved for
          confirmation · {countLabel(remaining_capacity, 'slot')} left
        </span>
      </div>
      <div className="wrap-anywhere">
        {responseLabel} · {target} · {contrast.label} {request.effect * contrast.divisor} · residual
        SD {request.noise} · two-sided 5% test
      </div>
      <ul className="space-y-1 text-xs">
        {preview.warnings.map((warning) => (
          <li key={warning}>{warning}</li>
        ))}
        {Array.from(warnings, ([warning, affected]) => (
          <li key={warning} className="text-warning">
            {affected.length < proposals.length && `${affected.join(', ')} · `}
            {warning}
          </li>
        ))}
      </ul>
      {sheet && (
        <>
          <PlannerTable
            title="Power and single-run loss"
            headers={[
              'Run sheet',
              'Power',
              'Worst power after one loss',
              'Rank / columns',
              'Residual df',
              'Target estimable',
              'Target estimable after any one loss',
              'Full rank after any one loss',
            ]}
          >
            {proposals.map(({ key, metrics }) => (
              <tr key={key} className={key === selected ? 'bg-accent' : 'bg-card'}>
                <th scope="row">
                  <label className="flex min-h-6 min-w-28 cursor-pointer items-center gap-2 @min-[44rem]:min-w-40">
                    <input
                      type="radio"
                      name={group}
                      value={key}
                      checked={key === selected}
                      onChange={() => setSelected(key)}
                      className="shrink-0 accent-primary"
                    />
                    {proposalLabel(key)}
                  </label>
                </th>
                <PowerCells metrics={metrics} />
              </tr>
            ))}
          </PlannerTable>
          <ComparisonDetails
            proposals={proposals}
            quadratic={request.model === 'full_quadratic'}
            responseLabel={responseLabel}
          />
          <h4 className="border-t pt-3 font-medium">Run sheet · {proposalLabel(sheet.key)}</h4>
          <PlannerTable
            key={sheet.key}
            title="Ordered settings"
            headers={[
              'Run order',
              'Standard order',
              ...factors.map(
                ({ name, active_version }, index) =>
                  `X${index + 1} · ${name} (${factorUnitLabel(active_version, units)})`
              ),
              'Center',
            ]}
          >
            {sheet.runs.map(({ standard_order, settings, center }, index) => (
              <tr key={standard_order} className="bg-card">
                <th scope="row">{index + 1}</th>
                <td>{standard_order}</td>
                {factors.map(({ id }) => (
                  <td className="font-mono whitespace-nowrap" key={id}>
                    {settings[id]}
                  </td>
                ))}
                <td>{center ? 'Yes' : 'No'}</td>
              </tr>
            ))}
          </PlannerTable>
        </>
      )}
    </section>
  );
}
