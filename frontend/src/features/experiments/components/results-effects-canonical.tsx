import type { EffectsFit } from '@/lib/api/endpoints/study-results';
import {
  comparisonFormatter,
  formatMeasurementValue,
  printsComparison,
} from '@/lib/format-measurement';
import { coordinateComparisons } from '../lib/printed-comparisons';

export function CanonicalAnalysis({
  analysis,
  fit,
}: {
  analysis: NonNullable<EffectsFit['canonical_analysis']>;
  fit: EffectsFit;
}) {
  return (
    <div className="space-y-2 text-sm">
      <h4 className="font-medium">Canonical analysis</h4>
      <dl className="flex flex-wrap gap-x-4 gap-y-1">
        <div className="flex gap-2">
          <dt>Classification</dt>
          <dd className="capitalize">{analysis.classification}</dd>
        </div>
        <div className="flex gap-2">
          <dt>Eigenvalues</dt>
          <dd className="font-mono tabular-nums">
            {analysis.eigenvalues.map(formatMeasurementValue).join(', ')}
          </dd>
        </div>
      </dl>
      <h5 className="font-medium">Stationary point of the fitted surface</h5>
      {analysis.classification === 'ridge' ? (
        <p>No unique stationary point</p>
      ) : (
        analysis.surfaces.map(({ levels, stationary_point }) => (
          <div key={JSON.stringify(levels)} className="overflow-x-auto rounded-md border bg-card">
            <table className="w-full text-left">
              {levels.length > 0 && (
                <caption className="border-b px-3 py-2 text-left font-medium">
                  {levels.join(' · ')}
                </caption>
              )}
              <thead className="text-muted-foreground border-b text-xs">
                <tr>
                  {['Factor', 'Coded', 'Natural units', 'Factor range'].map((heading) => (
                    <th key={heading} scope="col" className="px-3 py-2 font-medium">
                      {heading}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y">
                {stationary_point?.map((coordinate) => {
                  const { factor, coded, natural, in_range } = coordinate;
                  const coding = fit.factor_coding[factor];
                  const unit = coding.kind === 'numeric' ? coding.unit : null;
                  const comparisons = coordinateComparisons(coordinate, fit);
                  const format = comparisonFormatter(comparisons);
                  const tolerance = in_range && comparisons.some(({ decided }) => decided === 0);
                  const range = tolerance ? 'Within tolerance' : 'Within';
                  return (
                    <tr key={factor}>
                      <th scope="row" className="px-3 py-2 font-medium">
                        {factor}
                      </th>
                      <td className="px-3 py-2 font-mono tabular-nums">
                        {tolerance ? String(coded) : format(coded)}
                      </td>
                      <td className="px-3 py-2 font-mono tabular-nums">
                        {!tolerance && printsComparison(format, comparisons[1])
                          ? format(Number(natural), unit)
                          : `${natural} ${unit ?? ''}`}
                      </td>
                      <td className="px-3 py-2">{in_range ? range : 'Outside'}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ))
      )}
    </div>
  );
}
