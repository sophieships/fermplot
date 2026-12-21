import { useState } from 'react';
import type { DesignProposalRequest } from '@/lib/api/endpoints/design-planner';
import type { DesignCatalogUnit, Factor } from '@/lib/api/endpoints/experiment-design';
import { countLabel } from '@/lib/count-label';
import { formatMeasurementValue } from '@/lib/format-measurement';
import { DESIGN_PAGE_SIZE, designSelectClass, factorUnitLabel } from '../lib/design-utils';
import { type Mixed, mixedComparison } from '../lib/planner-mixed';
import { DesignPageNav } from './design-controls';
import { PlannerTable, plannerProbability } from './design-planner-table';

type Fit = Mixed['intact'];
type Loss = Mixed['losses'][number];
type Props = {
  metrics: Mixed;
  factors: Factor[];
};

const support = {
  tested: 'Tested',
  untested: 'Untested',
  hidden_extrapolation: 'Hidden extrapolation',
  not_estimable: 'Not estimable',
};
const rowLabel = 'min-w-28 max-w-48 whitespace-pre-wrap wrap-anywhere';
const disclosure =
  'cursor-pointer rounded py-1 font-medium focus-visible:outline-2 focus-visible:outline-ring';

function se(value: number | null) {
  return value === null ? 'Not estimable' : formatMeasurementValue(value);
}

function TargetCells({ fit, columns }: { fit: Fit; columns: number }) {
  const { rank, residual_df, target_pointwise_power: power } = fit;
  return (
    <>
      <td>
        {se(fit.standard_errors[0])}
        {rank < columns && fit.target_estimable && <span className="block text-xs">Estimable</span>}
      </td>
      <td className="font-medium">
        {power !== null
          ? plannerProbability(power)
          : rank < columns
            ? 'Rank deficient'
            : !residual_df
              ? 'No residual df'
              : 'Unavailable'}
      </td>
      <td>
        {rank} / {columns}
      </td>
      <td>{residual_df}</td>
    </>
  );
}

export const mixedHeaders = ['Target SE', 'Pointwise power', 'Rank / columns', 'Residual df'];

export function MixedCells({ metrics }: Pick<Props, 'metrics'>) {
  const { intact, columns, losses } = metrics;
  return (
    <>
      <TargetCells fit={intact} columns={columns} />
      {(['one_run', 'all_runs'] as const).map((key) => (
        <td key={key}>
          {losses.filter((loss) => loss[key].rank < columns).length} / {losses.length}
        </td>
      ))}
    </>
  );
}

export function MixedTarget({
  request,
  comparison,
  factors,
  responseLabel,
}: {
  request: DesignProposalRequest;
  comparison: Mixed['comparisons'][number];
  factors: Factor[];
  responseLabel: string;
}) {
  const { categorical, contrast_size, noise } = request;
  return (
    <div className="space-y-1 wrap-anywhere">
      <h4 className="font-medium whitespace-pre-wrap">
        Target · {mixedComparison(comparison, factors)}
      </h4>
      <div>
        {responseLabel} · full contrast magnitude {contrast_size} · residual SD {noise}
      </div>
      <div className="text-xs">
        The two-sided 5% test assumes a correct model and independent normal errors with common SD.
        Power applies to the prespecified target alone, before adjustment for selection or multiple
        comparisons.{' '}
        {comparison.levels.length === 2 &&
          comparison.term.length === 2 &&
          (categorical?.levels.length === 2
            ? 'With two labels, the interaction tests the difference between these two slopes.'
            : 'Effects tests the whole interaction across labels as a group.')}
      </div>
    </div>
  );
}

function OtherComparisons({ metrics, loss, factors }: Props & { loss: Loss }) {
  const [pageStart, setOffset] = useState(0);
  const [failedOnly, setFailedOnly] = useState(false);
  const { intact, comparisons } = metrics;
  const { one_run, all_runs } = loss;
  const other = comparisons.map((comparison, index) => ({ comparison, index })).slice(1);
  const failed = other.filter(({ index }) => all_runs.standard_errors[index] === null);
  const shown = failedOnly && failed.length ? failed : other;
  const offset = pageStart < shown.length ? pageStart : 0;
  return (
    <details className="space-y-2">
      <summary className={disclosure}>
        Other comparisons ·{' '}
        {failed.length
          ? `${failed.length} of ${other.length} not estimable`
          : `All ${other.length} estimable`}{' '}
        after setting loss
      </summary>
      <div className="flex flex-wrap items-center justify-between gap-2">
        {failed.length > 0 && (
          <label className="flex min-h-6 items-center gap-2">
            <input
              type="checkbox"
              checked={failedOnly}
              className="accent-primary"
              onChange={(event) => {
                setFailedOnly(event.target.checked);
                setOffset(0);
              }}
            />
            Only non-estimable after setting loss
          </label>
        )}
        <DesignPageNav
          offset={offset}
          total={shown.length}
          disabled={false}
          label="Other comparisons"
          onChange={setOffset}
        />
      </div>
      <PlannerTable
        key={offset}
        title="Other comparison standard errors"
        headers={['Comparison', 'Intact SE', 'SE after one loss', 'SE after setting loss']}
      >
        {shown.slice(offset, offset + DESIGN_PAGE_SIZE).map(({ comparison, index }) => (
          <tr key={index} className="bg-card">
            <th scope="row" className={rowLabel}>
              {mixedComparison(comparison, factors)}
            </th>
            <td>{se(intact.standard_errors[index])}</td>
            <td>{se(one_run.standard_errors[index])}</td>
            <td>{se(all_runs.standard_errors[index])}</td>
          </tr>
        ))}
      </PlannerTable>
    </details>
  );
}

function TargetPoints({ metrics, loss, factors }: Props & { loss: Loss }) {
  const { target_points, intact } = metrics;
  const axes = factors.filter(({ kind }) => kind === 'numeric');
  return (
    <details className="space-y-2">
      <summary className={disclosure}>Target means and signed weights</summary>
      <PlannerTable
        title="Target mean support"
        headers={['Label and numeric settings', 'Weight', 'Intact', 'Lose one', 'Lose setting']}
      >
        {target_points.map(({ level, codes, weight }, index) => (
          <tr key={index} className="bg-card">
            <th scope="row" className={rowLabel}>
              “{level}”
              {axes.map(({ id, name }) => (
                <div key={id}>
                  {name} {codes[id] === 0 ? 'midpoint' : codes[id] === 1 ? 'high' : 'low'}
                </div>
              ))}
            </th>
            <td>{formatMeasurementValue(weight)}</td>
            <td>{support[intact.target_support[index]]}</td>
            <td>{support[loss.one_run.target_support[index]]}</td>
            <td>{support[loss.all_runs.target_support[index]]}</td>
          </tr>
        ))}
      </PlannerTable>
    </details>
  );
}

function lossRisk({ one_run, all_runs, support_after_all_runs_lost }: Loss, columns: number) {
  if (one_run.rank < columns) return ' · rank loss after one run';
  if (all_runs.rank < columns) return ' · rank loss after setting loss';
  if (support_after_all_runs_lost === 'hidden_extrapolation')
    return ' · extrapolation after setting loss';
  return '';
}

function targetSupport(fit: Fit) {
  return [...new Set(fit.target_support)].map((key) => support[key]).join(' · ');
}

export function MixedLosses({ metrics, factors, units }: Props & { units: DesignCatalogUnit[] }) {
  const { losses, columns, intact } = metrics;
  const [index, setIndex] = useState(0);
  const loss = losses[index];
  const { replicates, one_run, all_runs } = loss;
  const category = factors.find(({ kind }) => kind === 'categorical')!;
  const axes = factors.filter(({ kind }) => kind === 'numeric');
  function setting({ settings }: Loss) {
    return [
      `${category.name} “${settings[category.id]}”`,
      ...axes.map(
        ({ name, id, active_version: version }) =>
          `${name} ${settings[id]}${version.dimensionless ? '' : ' ' + factorUnitLabel(version, units)}`
      ),
    ].join(' · ');
  }
  return (
    <section aria-label="Loss at one setting" className="min-w-0 space-y-2 border-t pt-3">
      <label className="block min-w-0 space-y-1">
        <span className="font-medium">Setting to lose</span>
        <select
          className={designSelectClass}
          value={index}
          onChange={(event) => setIndex(Number(event.target.value))}
        >
          {losses.map((item, i) => (
            <option key={i} value={i}>
              {i + 1}. {setting(item)} · {countLabel(item.replicates, 'run')}
              {lossRisk(item, columns)}
            </option>
          ))}
        </select>
      </label>
      <div className="text-xs whitespace-pre-wrap wrap-anywhere" aria-live="polite">
        {setting(loss)} · {countLabel(replicates, 'run')} · Mean after setting loss ·{' '}
        {support[loss.support_after_all_runs_lost]}
      </div>
      <PlannerTable
        title="Target after loss"
        headers={['Runs lost', ...mixedHeaders, 'Target mean support']}
      >
        {[
          { label: 'None', fit: intact },
          ...(replicates === 1
            ? [{ label: 'Only run (entire setting)', fit: all_runs }]
            : [
                { label: 'One replicate', fit: one_run },
                { label: `Entire setting (${replicates})`, fit: all_runs },
              ]),
        ].map(({ label, fit }) => (
          <tr key={label} className="bg-card">
            <th scope="row" className="max-w-28">
              {label}
            </th>
            <TargetCells fit={fit} columns={columns} />
            <td>{targetSupport(fit)}</td>
          </tr>
        ))}
      </PlannerTable>
      <TargetPoints metrics={metrics} loss={loss} factors={factors} />
      <OtherComparisons metrics={metrics} loss={loss} factors={factors} />
    </section>
  );
}
