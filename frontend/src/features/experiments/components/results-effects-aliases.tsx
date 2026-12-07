import type { EffectsFit } from '@/lib/api/endpoints/study-results';
import { formatMeasurementValue } from '@/lib/format-measurement';
import { termLabel } from '../lib/effects-display';

export function OmittedInteractions({
  interactions,
}: {
  interactions: EffectsFit['omitted_interactions'];
}) {
  return (
    <div className="space-y-2">
      <h4 className="text-sm font-medium">Interactions assumed absent</h4>
      <ul className="divide-y rounded-md border bg-card px-3 text-sm">
        {interactions.map(({ factors, aliases }) => (
          <li key={JSON.stringify(factors)} className="space-y-1 py-2 wrap-anywhere">
            <div className="font-medium">{termLabel(factors)}</div>
            {aliases.length > 0 && (
              <ul>
                {aliases.map(({ levels, with_factors, with_levels, correlation, kind }) => (
                  <li key={JSON.stringify([levels, with_factors, with_levels])}>
                    {termLabel(factors.map((factor, i) => `${factor} (${levels[i] ?? 'linear'})`))}
                    {' · '}
                    {kind === 'full' ? 'Fully aliased with' : 'Partially aliased with'}{' '}
                    {termLabel(
                      with_factors.map((factor, i) => `${factor} (${with_levels[i] ?? 'linear'})`)
                    )}{' '}
                    (r = {formatMeasurementValue(correlation)})
                  </li>
                ))}
              </ul>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
