import type { DesignProposalPreview } from '@/lib/api/endpoints/design-planner';
import type { DesignCatalogUnit, Factor, PlannedUnit } from '@/lib/api/endpoints/experiment-design';
import { countLabel } from '@/lib/count-label';
import { humanizeCode } from '@/lib/status';
import { plannedUnitLabel } from '../lib/design-utils';
import { columnHeaders, PlannerTable, plannerBlock, plannerColumns } from './design-planner-table';

export function PlannerBaseline({
  preview,
  planned,
  factors,
  units,
}: {
  preview: DesignProposalPreview;
  planned: PlannedUnit[];
  factors: Factor[];
  units: DesignCatalogUnit[];
}) {
  const {
    contributing_count,
    missing_unit_ids,
    pending_unit_ids,
    missing_settings,
    response_scale,
    prediction_block,
    proposals,
  } = preview;
  const byId = new Map(planned.map((unit) => [unit.id, unit]));
  const missing = missing_unit_ids.map((id) => byId.get(id)!);
  const pending = pending_unit_ids.map((id) => byId.get(id)!);
  const centers = missing.filter((unit) => unit.design_role === 'center_point').length;
  const repair = proposals.some(({ key }) => key === 'repair');
  return (
    <div className="min-w-0 space-y-2 rounded-md border bg-muted/30 px-3 py-2 tabular-nums">
      <div className="flex flex-wrap justify-between gap-x-4 gap-y-1 font-medium">
        <h4>
          Baseline ·{' '}
          {countLabel(contributing_count, response_scale ? 'current value' : 'planned unit')}
        </h4>
        <span className="whitespace-pre-wrap wrap-anywhere">
          Prediction block · {plannerBlock(prediction_block)}
        </span>
      </div>
      {response_scale && (
        <div>
          {missing.length ? (
            <>
              {repair ? 'Repair available' : 'Repair unavailable'} ·{' '}
              {countLabel(missing.length, 'missing result')} ({missing.length - centers} non-center,{' '}
              {countLabel(centers, 'center')}) · {countLabel(missing_settings.length, 'setting')}{' '}
              without a contributing replicate
            </>
          ) : (
            'No missing results to repair'
          )}
        </div>
      )}
      <details className="space-y-2" hidden={!missing.length && !pending.length}>
        <summary className="cursor-pointer rounded py-1 font-medium focus-visible:outline-2 focus-visible:outline-ring">
          {pending.length > 0 && (
            <>
              {pending.length} pending{' '}
              {response_scale ? '· excluded from baseline' : '· included in baseline'}
              {missing.length > 0 && ' · '}
            </>
          )}
          {missing.length > 0 && 'Review missing results'}
        </summary>
        <PlannerTable
          title="Missing results and pending units"
          headers={['Order', 'Planned unit', 'Status', 'Sample role', 'Design role', 'Block']}
        >
          {[...missing, ...pending].map((unit, index) => (
            <tr key={unit.id} className="bg-card">
              <th scope="row">{unit.position}</th>
              <td className="min-w-32 max-w-52 whitespace-pre-wrap wrap-anywhere">
                {plannedUnitLabel(unit)}
              </td>
              <td>{index < missing.length ? 'Missing result' : 'Pending run'}</td>
              <td>{humanizeCode(unit.sample_role)}</td>
              <td>{humanizeCode(unit.design_role)}</td>
              <td className="min-w-24 max-w-48 whitespace-pre-wrap wrap-anywhere">
                {plannerBlock(unit.block_label)}
              </td>
            </tr>
          ))}
        </PlannerTable>
        {missing_settings.length > 0 && (
          <>
            <h5 className="font-medium">Settings without a contributing replicate</h5>
            <PlannerTable
              title="Missing settings"
              headers={['Setting', ...columnHeaders(plannerColumns(factors, units))]}
            >
              {missing_settings.map((settings, index) => (
                <tr key={index} className="bg-card">
                  <th scope="row">{index + 1}</th>
                  {factors.map(({ id }) => (
                    <td className="font-mono whitespace-nowrap" key={id}>
                      {settings[id]}
                    </td>
                  ))}
                </tr>
              ))}
            </PlannerTable>
          </>
        )}
      </details>
    </div>
  );
}
