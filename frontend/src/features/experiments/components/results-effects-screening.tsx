import { Skeleton } from '@/components/ui/skeleton';
import type { EffectsScreeningFit } from '@/lib/api/endpoints/study-results';
import { dynamic } from '@/lib/dynamic';
import { comparisonFormatter } from '@/lib/format-measurement';
import { screeningComparisons, screeningNotes } from '../lib/printed-comparisons';

const ScreeningPlot = dynamic(
  () => import('./results-effects-plot-panels').then((module) => module.ScreeningPlot),
  { loading: () => <Skeleton className="h-60" /> }
);

export function ScreeningResults({ fit, unit }: { fit: EffectsScreeningFit; unit?: string }) {
  const format = comparisonFormatter(screeningComparisons(fit));
  return (
    <>
      <h4 className="text-sm font-medium">Exploratory: noise estimated from the effects</h4>
      <ScreeningPlot fit={fit} unit={unit} />
      <div className="overflow-x-auto rounded-md border bg-card">
        <table aria-label="Screening effects" className="w-full text-left text-sm">
          <thead className="text-muted-foreground border-b text-xs">
            <tr>
              {['Term', 'Effect', 'Beyond margin of error'].map((heading) => (
                <th key={heading} scope="col" className="px-3 py-2 font-medium">
                  {heading}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y">
            {fit.effects.map((effect) => {
              const notes = screeningNotes(format, effect, fit);
              return (
                <tr
                  key={effect.plotting_position}
                  className={effect.beyond_me ? 'bg-muted' : undefined}
                >
                  <th scope="row" className="px-3 py-2 font-medium">
                    {effect.term}
                  </th>
                  <td className="px-3 py-2 font-mono whitespace-nowrap tabular-nums">
                    {fit.scale === 'log'
                      ? `×${format(effect.effect)}`
                      : format(effect.effect, unit)}
                  </td>
                  <td className="px-3 py-2">
                    {notes.me || (effect.beyond_me ? 'Yes' : 'No')}
                    {notes.sme && <div>Beyond simultaneous margin of error: {notes.sme}</div>}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </>
  );
}
