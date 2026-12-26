import { useId } from 'react';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { useClosureSpecies } from '@/hooks/use-closure-species';
import { useSelectedMetrics } from '@/hooks/use-metric-search';
import type { AnalysisRunListItem } from '@/lib/api/endpoints/analysis';
import {
  BALANCE_ROLE_LABELS,
  balanceRoleLabel,
  closureEntryKey,
  closureEntryMetric,
  closureSpeciesName,
} from '@/lib/balance-role-labels';
import { dynamic } from '@/lib/dynamic';
import { formatMeasurement } from '@/lib/format-measurement';
import { formatTimestamp } from '@/lib/format-timestamp';
import { balanceDisplay, reasonLabel } from '@/lib/results-display';
import { humanizeCode } from '@/lib/status';
import {
  type ClosureEndpoint,
  type ElementLedger,
  formatClosureRatio,
  type MassLedger,
  readClosureResult,
} from '../lib/closure-result';

const ClosureThroughRunChart = dynamic(
  () => import('./closure-through-run-chart').then((module) => module.ClosureThroughRunChart),
  { loading: () => <Skeleton className="h-40 w-full" /> }
);

const shareFormat = new Intl.NumberFormat('en-US', {
  style: 'percent',
  maximumFractionDigits: 4,
});

const samplingLabels = {
  channel: 'Channel',
  samples: 'Samples',
  not_supplied: 'Not supplied',
};

const elementUnits: Record<ElementLedger['element'], string> = {
  carbon: 'mol C',
  nitrogen: 'mol N',
  electrons: 'mol e⁻',
};

function useClosureInputLabels(
  entries: NonNullable<ReturnType<typeof readClosureResult>>['speciesEntries']
) {
  const metricIds = entries.map(({ inputs }) =>
    Object.values(inputs).map(({ metric_id }) => metric_id)
  );
  const metrics = useSelectedMetrics(metricIds.flat()).data;
  const codes = metricIds.map((ids) => closureEntryMetric(ids, { metrics })?.species);
  const species = useClosureSpecies(codes.filter((code) => code != null)).data;
  const names = codes.map((code) => (code ? closureSpeciesName(code, { species }) : undefined));
  const roleLabel = (key: string) => balanceRoleLabel(key, names);

  const endpointLabel = ({
    channel,
    species: code,
  }: Extract<ClosureEndpoint['totals'], { reason: string }>) => {
    if (!code || channel === 'volume' || channel === 'sampled_volume')
      return channel && roleLabel(channel);
    const index = codes.indexOf(code);
    if (index === -1) return closureSpeciesName(code, { species });
    const { inputs } = entries[index];
    const role =
      channel === 'delivered' || channel === 'removed'
        ? channel
        : inputs.optical_density
          ? 'optical_density'
          : 'concentration';
    return roleLabel(`species.${index}.${role}`);
  };
  return { roleLabel, endpointLabel };
}

function ElementDistribution({
  ledger,
  missing,
  oxygenAbsent,
}: {
  ledger: ElementLedger;
  missing: string[];
  oxygenAbsent: boolean;
}) {
  const { terms, basis, totals, element } = ledger;
  const share = (amount: number) => shareFormat.format(amount / totals.in_mol);
  const hasOxygen =
    element === 'electrons' &&
    (totals.oxygen_mol !== 0 || (!oxygenAbsent && !missing.includes('oxygen')));
  return (
    <Table>
      <caption className="caption-top pb-1 text-left font-medium">Share of input</caption>
      <TableHeader>
        <TableRow>
          <TableHead scope="col">
            <span className="whitespace-normal">Species / basis</span>
          </TableHead>
          <TableHead scope="col" className="text-right">
            End
          </TableHead>
          <TableHead scope="col" className="text-right">
            Samples
          </TableHead>
          <TableHead scope="col" className="text-right">
            <span className="whitespace-normal">Gas / removed</span>
          </TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {Object.entries(basis)
          .filter(([species]) => species !== 'oxygen' || !hasOxygen)
          .map(([species, source]) => (
            <TableRow key={species}>
              <th scope="row" className="px-2 text-left font-medium wrap-anywhere">
                {humanizeCode(balanceRoleLabel(species))}
                <span className="block text-xs text-muted-foreground">{humanizeCode(source)}</span>
              </th>
              <TableCell className="text-right">
                {terms[species] && share(terms[species].end_mol)}
              </TableCell>
              <TableCell className="text-right">
                {terms[species] && share(terms[species].withdrawn_mol)}
              </TableCell>
              <TableCell className="text-right">
                {terms[species] && !missing.includes(species) && share(terms[species].removed_mol)}
              </TableCell>
            </TableRow>
          ))}
        {hasOxygen && (
          <TableRow>
            <th scope="row" className="px-2 text-left font-medium">
              {BALANCE_ROLE_LABELS.oxygen_uptake}
              {basis.oxygen && (
                <span className="block text-xs text-muted-foreground">
                  {humanizeCode(basis.oxygen)}
                </span>
              )}
            </th>
            <TableCell />
            <TableCell />
            <TableCell className="text-right">{share(totals.oxygen_mol)}</TableCell>
          </TableRow>
        )}
      </TableBody>
      <tfoot className="border-t">
        <TableRow>
          <th scope="row" className="px-2 text-left font-medium">
            Unaccounted
          </th>
          <TableCell colSpan={3} className="text-right">
            {share(totals.unaccounted_mol)}
          </TableCell>
        </TableRow>
      </tfoot>
    </Table>
  );
}

function MassDistribution({ ledger, oxygenAbsent }: { ledger: MassLedger; oxygenAbsent: boolean }) {
  const oxygen = oxygenAbsent ? null : ledger.net_oxygen_uptake_g;
  const input =
    Object.values(ledger.delivered_g).reduce((sum, grams) => sum + grams, ledger.start_mass_g) +
    (oxygen ?? 0);
  const groups = [
    {
      label: 'Mass in',
      rows: [
        ['Start mass', ledger.start_mass_g],
        ...Object.entries(ledger.delivered_g).map(
          ([solution, grams]) => [`Delivered · ${solution}`, grams] as const
        ),
        [BALANCE_ROLE_LABELS.oxygen_uptake, oxygen],
      ],
    },
    {
      label: 'Mass out',
      rows: [
        ['Samples', ledger.sampled_g, true],
        [BALANCE_ROLE_LABELS.carbon_dioxide_release, ledger.net_carbon_dioxide_release_g, true],
        ['Other mass removed', ledger.removed_g, true],
      ],
    },
    {
      label: 'End mass',
      rows: [
        ['Calculated end mass', ledger.calculated_end_mass_g],
        ['Measured end mass', ledger.measured_end_mass_g, true],
        ['Unaccounted', ledger.unaccounted_g, true],
      ],
    },
  ] as const;
  return (
    <Table>
      <caption className="caption-top pb-1 text-left font-medium">Mass ledger</caption>
      <TableHeader>
        <TableRow>
          <TableHead scope="col">Term</TableHead>
          <TableHead scope="col" className="text-right">
            Amount
          </TableHead>
          <TableHead scope="col" className="text-right whitespace-normal">
            Share of input
          </TableHead>
        </TableRow>
      </TableHeader>
      {groups.map(({ label, rows }) => (
        <TableBody key={label} aria-label={label}>
          <TableRow>
            <th
              scope="rowgroup"
              colSpan={3}
              className="px-2 pt-3 pb-1 text-left text-muted-foreground font-medium"
            >
              {label}
            </th>
          </TableRow>
          {rows.map(
            ([name, amount, showShare]) =>
              amount !== null && (
                <TableRow key={name}>
                  <th scope="row" className="px-2 text-left font-medium wrap-anywhere">
                    {name}
                  </th>
                  <TableCell className="text-right">{formatMeasurement(amount, 'g')}</TableCell>
                  <TableCell className="text-right">
                    {showShare && input > 0 && shareFormat.format(amount / input)}
                  </TableCell>
                </TableRow>
              )
          )}
        </TableBody>
      ))}
    </Table>
  );
}

function ClosureDistributionCard({
  label,
  study,
  completedAt,
  evidence,
}: {
  label: string;
  study: string;
  completedAt: string;
  evidence: NonNullable<ReturnType<typeof readClosureResult>>;
}) {
  const headingId = useId();
  const { result, element, mass, elementName, oxygenAbsent, speciesEntries } = evidence;
  const isMass = result.method === 'mass_closure:v1';
  const { coverage, missing_terms, operation_mode, reason, volume_source, withdrawal_source } =
    result;
  const partial = coverage === 'partial';
  const endpoints = element?.through_run;
  const ratioUnit = result.basis ?? (isMass ? 'g/g' : 'mol/mol');
  const { roleLabel, endpointLabel } = useClosureInputLabels(
    (result.role && closureEntryKey(result.role)) ||
      endpoints?.some(({ totals }) => 'species' in totals && totals.species)
      ? speciesEntries
      : []
  );
  const noSamples =
    withdrawal_source === 'samples' &&
    (mass?.sampled_g === 0 ||
      (element && Object.values(element.terms).every(({ withdrawn_mol }) => withdrawn_mol === 0)));
  const ratio = partial ? (mass?.closure ?? element?.totals.closure ?? null) : result.value;
  const display = result.outcome === 'value' ? undefined : balanceDisplay(result, roleLabel);
  const withheld =
    element?.totals.closure_withheld ?? (reason === 'too_little_consumed_to_judge' ? reason : null);
  const text =
    ratio === null
      ? withheld
        ? 'Ratio withheld'
        : display?.text
      : formatClosureRatio(ratio, ratioUnit);
  const detail = partial && reason ? reasonLabel(reason) : display?.detail;
  const unaccounted = isMass ? mass?.unaccounted_g : element?.totals.unaccounted_mol;
  const unaccountedUnit = isMass ? 'g' : element && elementUnits[element.element];
  const title = isMass
    ? 'Mass closure'
    : elementName
      ? `${humanizeCode(elementName)} closure`
      : 'Closure';

  return (
    <Card role="region" aria-labelledby={headingId}>
      <CardHeader>
        <CardTitle>
          <h3 id={headingId}>
            {label} · {title} · {study}
          </h3>
        </CardTitle>
        <div className="text-sm text-muted-foreground">
          Completed <time dateTime={completedAt}>{formatTimestamp(completedAt)}</time>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        <dl className="grid grid-cols-2 gap-x-4 gap-y-3 text-sm lg:grid-cols-4">
          <div>
            <dt className="text-muted-foreground">
              {isMass ? 'Inventory basis' : 'Net-conversion basis'}
            </dt>
            <dd className="font-medium tabular-nums wrap-anywhere">{text}</dd>
          </div>
          {unaccounted !== undefined && (
            <div>
              <dt className="text-muted-foreground">Unaccounted</dt>
              <dd className="font-medium tabular-nums">
                {unaccounted > 0 ? '+' : ''}
                {formatMeasurement(unaccounted, unaccountedUnit)}
              </dd>
            </div>
          )}
          {withdrawal_source && (
            <div>
              <dt className="text-muted-foreground">Sampling</dt>
              <dd>{noSamples ? 'None withdrawn' : samplingLabels[withdrawal_source]}</dd>
            </div>
          )}
          {volume_source && (
            <div>
              <dt className="text-muted-foreground">Volume source</dt>
              <dd>{humanizeCode(volume_source)}</dd>
            </div>
          )}
        </dl>
        <div className="space-y-1 text-sm text-muted-foreground empty:hidden">
          {detail && <p title={result.reason ?? undefined}>{detail}</p>}
          {withheld && withheld !== result.reason && (
            <p title={withheld}>{reasonLabel(withheld)}</p>
          )}
          {withdrawal_source === 'not_supplied' && (
            <p>No sampling data was supplied, so this closure excludes sample withdrawals.</p>
          )}
          {coverage === 'partial' && missing_terms.length > 0 && (
            <p>
              This partial result did not count{' '}
              {missing_terms
                .map((term) => humanizeCode(balanceRoleLabel(term)).toLowerCase())
                .join(', ')}
              .
            </p>
          )}
          {(operation_mode === 'continuous' || operation_mode === 'perfusion') && (
            <p>A run with a continuous liquid outflow is not closed.</p>
          )}
        </div>
        {element && (
          <ElementDistribution
            ledger={element}
            missing={missing_terms}
            oxygenAbsent={oxygenAbsent}
          />
        )}
        {mass && <MassDistribution ledger={mass} oxygenAbsent={oxygenAbsent} />}
        {endpoints?.some(({ totals }) => 'closure' in totals && totals.closure !== null) && (
          <ClosureThroughRunChart
            endpoints={endpoints}
            unit={ratioUnit}
            refusalInputLabel={endpointLabel}
          />
        )}
      </CardContent>
    </Card>
  );
}

export function StudyResponseClosureCards({ analysis }: { analysis: AnalysisRunListItem }) {
  const study = analysis.study_response;
  if (!study) return null;
  if (analysis.method_version !== 'closure:v1' && analysis.method_version !== 'mass_closure:v1')
    return null;
  return analysis.results.map(({ id, scalar_outputs }) => {
    const evidence = readClosureResult(scalar_outputs, analysis.parameters);
    return (
      evidence && (
        <ClosureDistributionCard
          key={id}
          label={study.response_label}
          study={study.experiment_name}
          completedAt={analysis.created_at}
          evidence={evidence}
        />
      )
    );
  });
}
