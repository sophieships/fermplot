import { useId, useState } from 'react';
import type {
  DesignProposalPreview,
  DesignProposalRequest,
} from '@/lib/api/endpoints/design-planner';
import type { DesignCatalogUnit, Factor, PlannedUnit } from '@/lib/api/endpoints/experiment-design';
import { countLabel } from '@/lib/count-label';
import { formatMeasurementValue } from '@/lib/format-measurement';
import type { PlannerAdoption } from '../hooks/use-planner-adoption';
import { plannerTermLabel, planningContrast } from '../lib/planner-draft';
import { ReviewButton } from './design-planner-adoption';
import { PlannerBaseline } from './design-planner-baseline';
import { MixedCells, MixedLosses, MixedTarget, mixedHeaders } from './design-planner-mixed';
import {
  PlannerTable,
  plannerColumns,
  plannerProbability,
  proposalLabel,
  SheetSettings,
} from './design-planner-table';

type Proposal = DesignProposalPreview['proposals'][number];
type Metrics = NonNullable<Proposal['metrics']>;
type ScoreRow = {
  label: string;
  metrics: Proposal['metrics'];
  proposal?: Proposal;
  shared?: number;
};

export function scoreRows(
  preview: Pick<DesignProposalPreview, 'baseline' | 'existing_count'>,
  proposals: Proposal[],
  alternatives: boolean
) {
  const rows: ScoreRow[] = [];
  if (preview.existing_count) rows.push({ label: 'Baseline', metrics: preview.baseline });
  for (const proposal of proposals) {
    const label = proposalLabel(proposal.key);
    const shared = proposal.shared_settings;
    rows.push({ label, metrics: proposal.metrics, proposal, shared });
    if (alternatives && proposal.alternative_phase) {
      rows.push({
        label: `Alternative · ${label} · ${proposal.alternative_label}`,
        metrics: proposal.alternative_phase,
        shared,
      });
    }
  }
  return rows;
}

export const powerHeaders = [
  'Power',
  'Worst power after one loss',
  'Rank / columns',
  'Residual df',
  'Target estimable',
  'Target estimable after any one loss',
  'Full rank after any one loss',
];

export function PowerCells({ metrics }: { metrics: Metrics | null }) {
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
          ? plannerProbability(power)
          : !estimable
            ? 'Not estimable'
            : residual_df === 0
              ? 'No residual df'
              : 'Unavailable'}
      </td>
      <td>
        {worst_loss_estimable === null
          ? '—'
          : worst_loss_power !== null
            ? plannerProbability(worst_loss_power)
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
      <td className="border-l">
        {worst_loss_estimable === null ? '—' : worst_loss_estimable ? 'Yes' : 'No'}
      </td>
      <td>{worst_loss_full_rank === null ? '—' : worst_loss_full_rank ? 'Yes' : 'No'}</td>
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

export function ComparisonDetails({
  proposals,
  rows,
  followUp,
  quadratic,
  responseLabel,
}: {
  proposals: Proposal[];
  rows: ScoreRow[];
  followUp: boolean;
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
          {rows.map(({ label, metrics: m }) => (
            <tr key={label} className="bg-card">
              <th scope="row" className="max-w-48 whitespace-pre-wrap wrap-anywhere">
                {label}
              </th>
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
          {rows.map(({ label, metrics: m }) => (
            <tr key={label} className="bg-card">
              <th scope="row" className="max-w-48 whitespace-pre-wrap wrap-anywhere">
                {label}
              </th>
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
            settings. {countLabel(shared.fixed_count, 'run')} fixed (
            {followUp ? 'baseline and centers' : 'centers'}) ·{' '}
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
  adoption,
  etag,
  preview,
  request,
  planned,
  responseLabel,
  factors,
  units,
}: {
  adoption?: PlannerAdoption;
  etag: string;
  preview: DesignProposalPreview;
  request: DesignProposalRequest;
  planned: PlannedUnit[];
  responseLabel: string;
  factors: Factor[];
  units: DesignCatalogUnit[];
}) {
  const group = useId();
  const columns = plannerColumns(factors, units);
  const { remaining_capacity } = preview;
  const proposals = preview.proposals.toSorted(
    (a, b) => Number(b.key === 'repair') - Number(a.key === 'repair')
  );
  const followUp = planned.length > 0;
  const [selected, setSelected] = useState(proposals[0]?.key);
  const [alternatives, setAlternatives] = useState(false);
  const rows = scoreRows(preview, proposals, alternatives);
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
          {countLabel(proposals.length, 'design')} ·{' '}
          {countLabel(request.count, followUp ? 'addition' : 'run')}
          {proposals.length > 1 && ' each'}
        </h4>
        <span className="text-sm tabular-nums">
          {followUp && `${preview.existing_count} of ${request.capacity} slots committed · `}
          {countLabel(request.centers ?? 0, 'center')} included · {request.reserve} reserved for
          confirmation · {countLabel(remaining_capacity, 'slot')} left
        </span>
      </div>
      {followUp && (
        <PlannerBaseline preview={preview} planned={planned} factors={factors} units={units} />
      )}
      {sheet?.mixed && (
        <MixedTarget
          request={request}
          comparison={sheet.mixed.comparisons[0]}
          factors={factors}
          responseLabel={responseLabel}
        />
      )}
      {request.effect !== undefined && (
        <div className="wrap-anywhere">
          {responseLabel} · {target} · {contrast.label} {request.effect * contrast.divisor} ·
          residual SD {request.noise} · two-sided 5% test
        </div>
      )}
      <ul className="space-y-1 text-xs wrap-anywhere">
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
          {followUp && (
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h4 className="font-medium">
                Baseline plus additions · loss of any one proposed run, including centers
              </h4>
              {proposals.some(({ alternative_phase }) => alternative_phase) && (
                <label className="flex min-h-6 items-center gap-2">
                  <input
                    type="checkbox"
                    className="accent-primary"
                    checked={alternatives}
                    onChange={(event) => setAlternatives(event.target.checked)}
                  />
                  Compare alternative blocks
                </label>
              )}
            </div>
          )}
          <PlannerTable
            title={request.categorical ? 'Pointwise power and rank' : 'Power and single-run loss'}
            headers={
              request.categorical
                ? [
                    'Run sheet',
                    ...mixedHeaders,
                    'Settings losing rank · one run',
                    'Settings losing rank · all runs',
                  ]
                : [
                    'Run sheet',
                    ...powerHeaders,
                    ...(followUp ? ['Settings shared with baseline'] : []),
                  ]
            }
          >
            {rows.map(({ label, metrics, proposal, shared }) => (
              <tr key={label} className={proposal?.key === selected ? 'bg-accent' : 'bg-card'}>
                <th scope="row" className="max-w-48 whitespace-pre-wrap wrap-anywhere">
                  {proposal ? (
                    <label className="flex min-h-6 min-w-28 cursor-pointer items-center gap-2 @min-[44rem]:min-w-40">
                      <input
                        type="radio"
                        name={group}
                        value={proposal.key}
                        checked={proposal.key === selected}
                        onChange={() => setSelected(proposal.key)}
                        className="shrink-0 accent-primary"
                      />
                      {label}
                    </label>
                  ) : (
                    label
                  )}
                </th>
                {proposal?.mixed ? (
                  <MixedCells metrics={proposal.mixed} />
                ) : !metrics && !proposal ? (
                  <td colSpan={7}>No contributing units</td>
                ) : (
                  <PowerCells metrics={metrics} />
                )}
                {followUp && <td>{shared ?? '—'}</td>}
              </tr>
            ))}
          </PlannerTable>
          {sheet.mixed ? (
            <MixedLosses key={`losses:${sheet.key}`} metrics={sheet.mixed} factors={columns} />
          ) : (
            <ComparisonDetails
              proposals={proposals}
              rows={rows}
              followUp={followUp}
              quadratic={request.model === 'full_quadratic'}
              responseLabel={responseLabel}
            />
          )}
          <div className="flex flex-wrap items-center justify-between gap-2 border-t pt-3">
            <h4 className="font-medium">
              {followUp ? 'Proposed additions' : 'Run sheet'} · {proposalLabel(sheet.key)}
            </h4>
            {adoption && (
              <ReviewButton
                key={sheet.key}
                adoption={adoption}
                review={{
                  request,
                  proposal: sheet,
                  digest: preview.digest,
                  etag,
                  warnings: preview.warnings,
                  columns,
                  responseLabel,
                }}
              />
            )}
          </div>
          <SheetSettings
            key={sheet.key}
            runs={sheet.runs}
            columns={columns}
            axes={followUp ? request.factors : undefined}
            block={followUp ? (request.block_label ?? null) : undefined}
          />
        </>
      )}
    </section>
  );
}
