import type { ReactNode } from 'react';
import type {
  DesignProposalPreview,
  DesignProposalRequest,
} from '@/lib/api/endpoints/design-planner';
import type { DesignCatalogUnit, Factor } from '@/lib/api/endpoints/experiment-design';
import { formatMeasurementBounds } from '@/lib/format-measurement';
import { blockLabel } from '@/lib/results-display';
import { humanizeCode } from '@/lib/status';
import { scaledConditionDecimal } from '@/lib/validation/experiment-design.schema';
import { factorUnitLabel } from '../lib/design-utils';
import { percent } from '../lib/effects-display';

const designs: Record<string, string> = {
  three_level: 'Three-level design',
  full_factorial: 'Full factorial',
  plackett_burman: 'Plackett–Burman',
  definitive_screening: 'Definitive screening',
  face_centered_ccd: 'Face-centered composite',
  box_behnken: 'Box–Behnken',
  targeted: 'Targeted search',
  d_optimal: 'D-optimal search',
  i_optimal: 'I-optimal search',
  surface_points: 'Axial points',
  repeats: 'Repeats',
  foldover: 'Mirror foldover',
  repair: 'Repair',
  crossed_factorial: 'Crossed factorial',
  crossed_face_centered_ccd: 'Crossed face-centered composite',
  crossed_box_behnken: 'Crossed Box–Behnken',
};

export function proposalLabel(key: string) {
  return Object.hasOwn(designs, key) ? designs[key] : humanizeCode(key);
}

export function plannerProbability(value: number, target?: number) {
  const bound = value < 0.0001 ? '< 0.01%' : value > 0.9999 ? '> 99.99%' : null;
  if (bound) return target !== undefined && value < target ? `${bound} · Below target` : bound;
  const label = percent(value);
  if (target !== undefined && value !== target && label === percent(target)) {
    const [distinct] = formatMeasurementBounds(value * 100, target * 100);
    return `${distinct}%`;
  }
  return label;
}

export function PlannerTable({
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

export type PlannerColumn = Pick<Factor, 'id' | 'kind' | 'name'> & { unit?: string | null };

export function plannerColumns(factors: Factor[], units: DesignCatalogUnit[]): PlannerColumn[] {
  return factors.map(({ id, kind, name, active_version }) => ({
    id,
    kind,
    name,
    unit: active_version.dimensionless ? null : factorUnitLabel(active_version, units),
  }));
}

export function columnHeaders(columns: PlannerColumn[]) {
  return columns.map(({ name, kind, unit }, index) =>
    kind === 'categorical'
      ? name
      : `X${index + 1} · ${name}${unit === undefined ? '' : ' (' + (unit ?? 'Dimensionless') + ')'}`
  );
}

export function plannerBlock(label: string | null) {
  return label === null ? blockLabel(null) : `“${label}”`;
}

function runRole(
  run: DesignProposalPreview['proposals'][number]['runs'][number],
  axes: DesignProposalRequest['factors']
) {
  if (run.center) return 'Center';
  const midpoint = axes.every(
    ({ factor_id, low, high }) =>
      scaledConditionDecimal(run.settings[factor_id])! * BigInt(2) ===
      scaledConditionDecimal(low)! + scaledConditionDecimal(high)!
  );
  return midpoint ? 'Non-center at midpoint' : 'Non-center';
}

export function OrderedSettings({
  factors,
  units,
  ...props
}: Omit<SheetProps, 'columns'> & { factors: Factor[]; units: DesignCatalogUnit[] }) {
  return <SheetSettings {...props} columns={plannerColumns(factors, units)} />;
}

type SheetProps = {
  runs: DesignProposalPreview['proposals'][number]['runs'];
  columns: PlannerColumn[];
  title?: string;
  axes?: DesignProposalRequest['factors'];
  block?: string | null;
  unitIds?: string[];
};

export function SheetSettings({
  runs,
  columns,
  unitIds,
  title = 'Ordered settings',
  axes,
  block,
}: SheetProps) {
  return (
    <PlannerTable
      title={title}
      headers={[
        'Run order',
        'Standard order',
        ...(block !== undefined ? ['Block'] : []),
        ...(axes ? ['Role'] : []),
        ...columnHeaders(columns),
        ...(unitIds ? ['Planned unit ID'] : []),
        ...(!axes ? ['Center'] : []),
      ]}
    >
      {runs.map((run, index) => (
        <tr key={run.standard_order} className="bg-card">
          <th scope="row">{index + 1}</th>
          <td>{run.standard_order}</td>
          {block !== undefined && (
            <td className="min-w-24 max-w-48 whitespace-pre-wrap wrap-anywhere">
              {plannerBlock(block)}
            </td>
          )}
          {axes && <td className="min-w-28">{runRole(run, axes)}</td>}
          {columns.map(({ id, kind }) => (
            <td
              className={
                kind === 'categorical'
                  ? 'font-mono min-w-24 max-w-48 whitespace-pre-wrap wrap-anywhere'
                  : 'font-mono whitespace-nowrap'
              }
              key={id}
            >
              {run.settings[id]}
            </td>
          ))}
          {unitIds && <td className="font-mono text-xs whitespace-nowrap">{unitIds[index]}</td>}
          {!axes && <td>{run.center ? 'Yes' : 'No'}</td>}
        </tr>
      ))}
    </PlannerTable>
  );
}
