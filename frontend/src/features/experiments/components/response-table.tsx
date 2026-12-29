import { Button } from '@/components/ui/button';
import type { BalanceMethodOption } from '@/lib/api/endpoints/balance-methods';
import type { DesignCatalogUnit } from '@/lib/api/endpoints/experiment-design';
import type { ResponseDefinition } from '@/lib/api/endpoints/experiment-responses';
import { countLabel } from '@/lib/count-label';
import { METHOD_LABELS } from '@/lib/response-method-labels';
import type { EventSelector } from '@/lib/validation/experiment-responses.schema';
import type { ClosureCatalog } from '../lib/closure-drafts';
import { OBJECTIVE_LABELS } from '../lib/response-drafts';
import { supportsResponseEditing } from '../lib/response-editability';
import type { MetricChoice } from '../lib/response-spec-drafts';
import { ResponseDefinitionDetails } from './response-definition-details';

function eventSummary(event: EventSelector): string {
  if (event.policy === 'unique_event_kind:v1') return `event ${event.event_kind}`;
  if (event.policy === 'explicit_per_run:v1')
    return `event bound in ${countLabel(event.bindings.length, 'run')}`;
  return 'unknown event selector';
}

function windowSummary(spec: ResponseDefinition['active_spec']['spec']): string {
  const window = spec.selection.window;
  switch (window.kind) {
    case 'all':
      return 'every observation';
    case 'interval':
      return `${window.start_hours}–${window.end_hours} h`;
    case 'phase':
      if (window.phase.policy === 'unique_phase_type:v1') return `phase ${window.phase.phase_type}`;
      if (window.phase.policy === 'explicit_per_run:v1')
        return `phase bound in ${countLabel(window.phase.bindings.length, 'run')}`;
      return 'unknown phase selector';
    case 'event':
      return eventSummary(window.event);
    case 'event_span':
      return `${eventSummary(window.start)} to ${eventSummary(window.end)}`;
    default:
      return 'unknown window';
  }
}

function objectiveSummary(row: ResponseDefinition): string {
  if (!Object.hasOwn(OBJECTIVE_LABELS, row.objective)) return 'Unknown objective';
  const label = OBJECTIVE_LABELS[row.objective];
  if (row.objective === 'target') return `${label} ${row.target_value}`;
  if (row.objective === 'within_range') return `${label} ${row.range_low} to ${row.range_high}`;
  return label;
}

export function ResponseTable({
  experimentId,
  responses,
  metrics,
  units,
  balanceMethods,
  closureCatalog,
  onEdit,
}: {
  experimentId: string;
  responses: readonly ResponseDefinition[];
  metrics: readonly MetricChoice[];
  units: readonly DesignCatalogUnit[];
  balanceMethods: readonly BalanceMethodOption[];
  closureCatalog: ClosureCatalog;
  onEdit?: (response: ResponseDefinition) => void;
}) {
  const metricName = (id: string) => {
    const metric = metrics.find((row) => row.id === id);
    return metric
      ? `${metric.display_name}${metric.is_active === false ? ' (inactive)' : ''}`
      : 'Metric unavailable';
  };
  const unitLabel = (version: ResponseDefinition['active_spec']) =>
    'inputs' in version
      ? (version.output_basis ?? version.output_unit_symbol)
      : version.output_dimensionless
        ? 'dimensionless'
        : (units.find((unit) => unit.id === version.output_unit_id)?.symbol ?? 'unit unavailable');
  return (
    <div
      className="overflow-x-auto rounded-md border bg-card"
      role="region"
      aria-label="Response definitions"
      tabIndex={0}
    >
      <table className="w-full min-w-[720px] text-left text-sm">
        <caption className="sr-only">Response definitions with their active calculation</caption>
        <thead className="text-muted-foreground border-b text-xs">
          <tr>
            {[
              'Order',
              'Response',
              'Objective',
              'Calculation',
              'State',
              ...(onEdit ? ['Actions'] : []),
            ].map((label) => (
              <th key={label} scope="col" className="px-3 py-2 font-medium">
                {label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y">
          {responses.map((row) => (
            <tr key={row.id}>
              <td className="px-3 py-3 font-mono tabular-nums">{row.position}</td>
              <th scope="row" className="max-w-64 px-3 py-3 font-medium break-words">
                {row.label}
                {row.is_primary && (
                  <span className="ml-2 rounded border px-1.5 text-xs font-normal">Primary</span>
                )}
              </th>
              <td className="px-3 py-3">{objectiveSummary(row)}</td>
              <td className="max-w-80 px-3 py-3 break-words">
                {Object.hasOwn(METHOD_LABELS, row.active_spec.method)
                  ? METHOD_LABELS[row.active_spec.method]
                  : 'Unknown method'}{' '}
                of{' '}
                {'inputs' in row.active_spec
                  ? row.active_spec.inputs.map((input) => metricName(input.metric_id)).join(', ')
                  : metricName(row.active_spec.metric_id)}
                , {windowSummary(row.active_spec.spec)}, in {unitLabel(row.active_spec)}
                <span className="text-muted-foreground ml-2 text-xs">
                  Version {row.active_spec.version}
                </span>
                <ResponseDefinitionDetails
                  experimentId={experimentId}
                  response={row}
                  units={units}
                  metricName={metricName}
                  closureCatalog={closureCatalog}
                />
              </td>
              <td className="px-3 py-3">{row.retired_at ? 'Retired' : 'Active'}</td>
              {onEdit && (
                <td className="px-3 py-3">
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={
                      Boolean(row.retired_at) || !supportsResponseEditing(row, balanceMethods)
                    }
                    aria-label={`Edit response ${row.label}`}
                    onClick={() => onEdit(row)}
                  >
                    Edit
                  </Button>
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
