import type { SizingRead } from '@/lib/api/endpoints/design-planner';
import type { DesignCatalogUnit, Factor } from '@/lib/api/endpoints/experiment-design';
import { countLabel } from '@/lib/count-label';
import type { PlannerAdoption, SizedEvidence } from '../hooks/use-planner-adoption';
import { plannerResponseLabel } from '../lib/planner-draft';
import { ReviewButton } from './design-planner-adoption';
import { plannerColumns, proposalLabel, SheetSettings } from './design-planner-table';
import { CountRanges, policyLabels, SizedSheet, SizingQuestion } from './design-sizing-evidence';

const policies = ['intact', 'any_one_loss'] as const;

function resultLabel(title: string, sheet: SizingRead['intact']['first_found']) {
  const outcome = sheet
    ? `First found · ${countLabel(sheet.count, 'run')}`
    : 'No qualifying count found';
  return `${title} · ${outcome}`;
}

export function SizingAnnouncement({ sizing }: { sizing?: SizingRead }) {
  return (
    <div role="status" className="sr-only">
      {sizing && (
        <>
          Results for the listed layouts.{' '}
          {policies
            .map((key) => resultLabel(policyLabels[key], sizing[key].first_found))
            .join('. ')}
        </>
      )}
    </div>
  );
}

export function SizingResults({
  sizing,
  factors,
  units,
  adoption,
  etag,
}: {
  sizing: SizingRead;
  factors: Factor[];
  units: DesignCatalogUnit[];
  adoption?: PlannerAdoption;
  etag: string;
}) {
  const {
    inputs,
    layouts,
    response_label,
    response_unit_symbol,
    algorithm_version,
    scenarios,
    warnings,
  } = sizing;
  const columns = plannerColumns(factors, units);
  const responseLabel = plannerResponseLabel(
    response_label
      ? { label: response_label, unit_symbol: response_unit_symbol, scale: inputs.analysis_scale }
      : undefined,
    inputs.analysis_scale
  );
  return (
    <section aria-label="Run counts" className="min-w-0 space-y-3 border-t pt-4 tabular-nums">
      <h4 className="font-medium">First qualifying counts among searched layouts</h4>
      <SizingQuestion
        request={inputs}
        columns={columns}
        responseLabel={responseLabel}
        version={algorithm_version}
      />
      <div className="text-xs text-muted-foreground">
        Catalog limit {sizing.count_limit} runs
        {layouts.length > 0 &&
          ` · ${Array.from(new Set(layouts.map(({ family }) => proposalLabel(family)))).join(', ')}`}
      </div>
      {policies.map((policy) => {
        const title = policyLabels[policy];
        const { first_found: sheet, ranges, digest } = sizing[policy];
        const selection: SizedEvidence | null = sheet && {
          policy,
          request: inputs,
          proposal: sheet,
          algorithm_version,
          scenarios,
          warnings,
          ranges,
        };
        return (
          <section key={policy} aria-label={title} className="min-w-0 space-y-2 border-t pt-3">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h5 className="font-medium">{resultLabel(title, sheet)}</h5>
              {sheet && <span>Would leave {countLabel(sheet.remaining_capacity, 'slot')}</span>}
            </div>
            <CountRanges ranges={ranges} found={!!sheet} />
            {selection && (
              <>
                <SizedSheet {...selection} />
                <details className="space-y-2">
                  <summary className="cursor-pointer rounded py-1 font-medium focus-visible:outline-2 focus-visible:outline-ring">
                    Ordered settings · {title}
                  </summary>
                  <SheetSettings
                    title={`Ordered settings · ${title}`}
                    runs={selection.proposal.runs}
                    columns={columns}
                  />
                </details>
                {adoption && digest && (
                  <ReviewButton
                    key={digest}
                    adoption={adoption}
                    review={{ ...selection, digest, etag, columns, responseLabel }}
                  />
                )}
              </>
            )}
          </section>
        );
      })}
    </section>
  );
}
