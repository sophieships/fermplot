import type { ReactNode } from 'react';
import type { DesignProposalPreview } from '@/lib/api/endpoints/design-planner';
import type { DesignCatalogUnit, Factor } from '@/lib/api/endpoints/experiment-design';
import { formatMeasurementBounds } from '@/lib/format-measurement';
import { humanizeCode } from '@/lib/status';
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

export function OrderedSettings({
  runs,
  factors,
  units,
  title = 'Ordered settings',
}: {
  runs: DesignProposalPreview['proposals'][number]['runs'];
  factors: Factor[];
  units: DesignCatalogUnit[];
  title?: string;
}) {
  return (
    <PlannerTable
      title={title}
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
      {runs.map(({ standard_order, settings, center }, index) => (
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
  );
}
