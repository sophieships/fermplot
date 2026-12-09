import { useId, useState } from 'react';
import { z } from 'zod';
import { LoadError } from '@/components/load-error';
import { Label } from '@/components/ui/label';
import type { components } from '@/lib/api/generated/openapi';
import { useDesignFactors, useDesignUnits } from '../hooks/use-design-pages';
import { factorStratumLabels } from '../lib/analysis-plan-display';
import { designSelectClass, plannedUnitLabel } from '../lib/design-utils';
import { DesignPageNav } from './design-controls';

export function AnalysisPlanSplitPlot({
  experimentId,
  strata,
  onChange,
}: {
  experimentId: string;
  strata: Readonly<Record<string, components['schemas']['FactorStratum']>>;
  onChange: (id: string, value: components['schemas']['FactorStratum'] | '') => void;
}) {
  const id = useId();
  const factors = useDesignFactors(experimentId, 0, false, true);
  const [showLabels, setShowLabels] = useState(false);
  return (
    <fieldset className="space-y-3">
      <legend className="text-sm font-medium">Split-plot design</legend>
      {factors.isError ? (
        <LoadError error={factors.error} onRetry={() => void factors.refetch()} />
      ) : null}
      {factors.isPending && <p role="status">Loading factors…</p>}
      {factors.data?.data.factors.map((factor) => (
        <div key={factor.id} className="space-y-1">
          <Label htmlFor={`${id}-${factor.id}`}>{factor.name} stratum</Label>
          <select
            id={`${id}-${factor.id}`}
            className={designSelectClass}
            value={strata[factor.id] ?? ''}
            onChange={(event) => {
              const value = z.enum(['', 'whole_plot', 'sub_plot']).parse(event.target.value);
              onChange(factor.id, value);
            }}
          >
            <option value="">Undeclared</option>
            {Object.entries(factorStratumLabels).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </div>
      ))}
      <details onToggle={(event) => setShowLabels(event.currentTarget.open)}>
        <summary className="cursor-pointer text-sm font-medium">Whole-plot labels</summary>
        {showLabels && <WholePlotLabels experimentId={experimentId} />}
      </details>
    </fieldset>
  );
}

function WholePlotLabels({ experimentId }: { experimentId: string }) {
  const [offset, setOffset] = useState(0);
  const query = useDesignUnits(experimentId, offset, false, true);
  if (query.error) return <LoadError error={query.error} onRetry={() => void query.refetch()} />;
  if (!query.data) return <p role="status">Loading units…</p>;
  const { units, total } = query.data.data;
  return (
    <div className="space-y-2 pt-2 text-sm">
      <dl className="divide-y rounded-md border">
        {units.map((unit) => (
          <div key={unit.id} className="flex justify-between gap-2 px-3 py-2">
            <dt>{plannedUnitLabel(unit)}</dt>
            <dd>{unit.whole_plot_label ?? '—'}</dd>
          </div>
        ))}
      </dl>
      <DesignPageNav
        offset={offset}
        total={total}
        disabled={query.isFetching}
        label="Whole-plot label pages"
        onChange={setOffset}
      />
    </div>
  );
}
