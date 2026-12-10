import { useQuery } from '@tanstack/react-query';
import { type DryWeightFactor, organismsAPI } from '@/lib/api/endpoints/organisms';
import type { RunDetail } from '@/lib/api/endpoints/runs';
import { dryWeightFactorsKey } from '@/lib/run-query-keys';

const factorNumber = new Intl.NumberFormat('en-US', {
  minimumFractionDigits: 2,
  maximumFractionDigits: 20,
});

function factorRange({
  factor_min_g_per_l_per_od: minimum,
  factor_max_g_per_l_per_od: maximum,
}: Pick<DryWeightFactor, 'factor_min_g_per_l_per_od' | 'factor_max_g_per_l_per_od'>) {
  return minimum === maximum
    ? factorNumber.format(minimum)
    : `${factorNumber.format(minimum)}–${factorNumber.format(maximum)}`;
}

export function DryWeightFactorHint({
  organism,
}: {
  organism: NonNullable<RunDetail['organism']>;
}) {
  const { data } = useQuery({
    queryKey: dryWeightFactorsKey(organism.code),
    queryFn: ({ signal }) => organismsAPI.dryWeightFactors(organism.code, { signal }),
  });
  if (!data?.range_600_nm) return null;

  const { count } = data.range_600_nm;
  return (
    <div className="min-w-0 text-sm text-muted-foreground">
      <p className="text-xs">
        Published at 600 nm: {factorRange(data.range_600_nm)} g/L per unit for{' '}
        <i>{organism.scientific_name}</i>{' '}
        <span className="whitespace-nowrap">
          ({count} {count === 1 ? 'source' : 'sources'})
        </span>
      </p>
      <details>
        <summary className="min-h-6 cursor-pointer py-1 text-foreground">Sources</summary>
        <ul className="grid gap-3 border-l pl-3 wrap-anywhere">
          {data.rows.map((row) => {
            const link = row.doi ? `https://doi.org/${row.doi}` : row.url;
            return (
              <li key={JSON.stringify([row.doi, row.url, row.locator, row.strain, row.instrument])}>
                <div>
                  <strong className="font-medium text-foreground">{factorRange(row)} g/L</strong>
                  {' per unit · '}
                  {row.authors} ({row.year}){row.journal && ` · ${row.journal}`}
                  {link && (
                    <>
                      {' · '}
                      <a
                        href={link}
                        target="_blank"
                        rel="noreferrer"
                        className="text-primary underline underline-offset-2"
                      >
                        {row.doi ?? 'Source'}
                      </a>
                    </>
                  )}
                </div>
                <div>{row.locator}</div>
                <div>
                  {[row.strain, row.wavelength_nm && `${row.wavelength_nm} nm`, row.instrument]
                    .filter(Boolean)
                    .join(' · ')}
                </div>
              </li>
            );
          })}
        </ul>
      </details>
    </div>
  );
}
