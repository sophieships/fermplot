import { z } from 'zod';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import type { ArtifactMaterializationRead, ResultReview } from '@/lib/api/endpoints/artifacts';
import type { ResponseEffects } from '@/lib/api/endpoints/study-results';
import { countLabel } from '@/lib/count-label';
import { formatMeasurement, formatMeasurementValue } from '@/lib/format-measurement';
import { formatTimestamp } from '@/lib/format-timestamp';
import { decimalKey } from '@/lib/level-order';
import { KPI_STATISTIC_LABELS, kpiUnit } from '@/lib/render/kpi-rendering';
import { humanizeCode } from '@/lib/status';
import { ArtifactPayloadSchema } from '@/lib/validation/artifacts.schema';
import { UuidSchema } from '@/lib/validation/common.schema';
import { percent } from '../lib/effects-display';
import { intervalFormatter } from '../lib/printed-comparisons';
import { EffectsView } from './results-effects';
import { ReviewRuns } from './review-runs';

type Kpi = NonNullable<ResultReview['kpi']>;
type Note = NonNullable<ResultReview['note']>;
type Citation = Exclude<Note['narrative'][number], string>;

function fitted(response: ResponseEffects | null) {
  const fit = response?.fit;
  return fit && 'cells' in fit ? fit : null;
}

type Level = string | { center: string; unit: string | null };

function treatmentKey(versions: string[], levels: Level[]) {
  if (
    !versions?.length ||
    versions.length !== levels.length ||
    new Set(versions).size !== versions.length
  )
    return null;
  const pairs = versions.map((id, i) => [id, levels[i]] as const);
  return JSON.stringify(pairs.sort(([a], [b]) => a.localeCompare(b)));
}

function indexRows<T>(rows: T[], keyOf: (row: T) => string | null) {
  const index = new Map<string, T | null>();
  for (const row of rows) {
    const key = keyOf(row);
    if (key) index.set(key, index.has(key) ? null : row);
  }
  return index;
}

function meansIndex(kpi: Kpi | null) {
  return indexRows(kpi?.treatments ?? [], ({ levels }) =>
    treatmentKey(
      levels.map((item) => item.factor_version_id),
      levels.map((item) => item.level)
    )
  );
}

function effectsIndex(effects: ResponseEffects | null, versions: Record<string, string>) {
  const fit = fitted(effects);
  return indexRows(fit?.cells ?? [], ({ levels }) => {
    if (!fit || !versions || !fit.factors.every((name) => Object.hasOwn(versions, name)))
      return null;
    let i = 0;
    const values = fit.factors.map((name) => {
      const coding = fit.factor_coding[name];
      return coding.kind === 'categorical'
        ? levels[i++]
        : { center: decimalKey(coding.center), unit: coding.unit };
    });
    const ids = fit.factors.map((name) => versions[name]);
    return i === levels.length ? treatmentKey(ids, values) : null;
  });
}

function changedValue<T>(
  saved: Map<string, T | null>,
  current: Map<string, T | null>,
  value: (row: T) => number | null,
  print = (row: T) => formatMeasurementValue(value(row))
) {
  for (const [key, row] of saved) {
    const match = current.get(key);
    if (row && match && value(row) !== value(match) && print(row) !== print(match)) return true;
  }
  return false;
}

function DraftNote({ note, review }: { note: Note; review: ResultReview }) {
  const { kpi, effects } = review;
  const means = meansIndex(kpi);
  const estimates = effectsIndex(effects, review.effects_factor_version_ids);

  function citationText(part: Citation) {
    const key = treatmentKey(note.factor_version_ids, part.levels);
    if (review.whole_current || !key) return 'Unresolved';
    const estimate = part.request === 'means' ? null : estimates.get(key);
    const value = part.request === 'means' ? means.get(key)?.[part.field] : estimate?.[part.field];
    if (value == null) return 'Unresolved';
    const unit =
      part.field === 'units' || part.field === 'eligible_count'
        ? null
        : part.request === 'means'
          ? kpi?.unit_symbol
          : effects?.output_unit?.symbol;
    return (estimate ? intervalFormatter(estimate) : formatMeasurement)(value, unit);
  }

  return (
    <section className="space-y-2 border-l-2 pl-4 text-sm wrap-anywhere">
      <h3 className="font-medium">
        Author’s interpretation · {humanizeCode(note.intent)} · Needs review
      </h3>
      <div className="text-base font-medium">{note.question}</div>
      {note.narrative.map((part, index) =>
        typeof part === 'string' ? (
          <div key={index} className="whitespace-pre-wrap">
            {part}
          </div>
        ) : (
          <div key={index} className="font-mono text-xs">
            Current {part.request === 'means' ? 'run summary' : 'Effects'} ·{' '}
            {part.levels.join(' / ')} · {humanizeCode(part.field)} · {citationText(part)}
          </div>
        )
      )}
    </section>
  );
}

function Scope({ review, switchScope }: { review: ResultReview; switchScope: () => void }) {
  const outside = Object.values(review.outside);
  const changed = outside.length > 0 || review.missing.length > 0;
  const changedRuns = review.runs.filter((run) => run.changes.length);
  const changes = review.changes.map(humanizeCode);
  if (changedRuns.length)
    changes.push(
      countLabel(changedRuns.length, 'run with changed inputs', 'runs with changed inputs')
    );
  return (
    <>
      {changes.length > 0 && (
        <Alert variant="warning">
          <AlertDescription>
            <strong>{review.note ? 'Differences from the draft' : 'Inputs changed'}</strong>{' '}
            {changes.join(' · ')}
          </AlertDescription>
        </Alert>
      )}
      {(changed || review.whole_current) && (
        <Alert variant="warning">
          <AlertDescription>
            <div className="space-y-2">
              <strong>
                {review.whole_current ? 'Whole current study' : 'Original selection'} ·{' '}
                {countLabel(review.original.length, 'original run')}
              </strong>
              <details>
                <summary className="cursor-pointer">Original run IDs</summary>
                {review.original.join(', ')}
              </details>
              {outside.length > 0 && (
                <div>Outside the original selection · {outside.join(', ')}</div>
              )}
              {review.missing.length > 0 && (
                <details>
                  <summary className="cursor-pointer">
                    {countLabel(review.missing.length, 'original run')} unavailable
                  </summary>
                  {review.missing.join(', ')}
                </details>
              )}
              {!review.whole_current && (
                <div>
                  {!review.kpi && 'The original selection cannot be replayed. '}Effects requires all
                  current home runs.
                </div>
              )}
              <Button size="sm" variant="outline" onClick={switchScope}>
                {review.whole_current
                  ? 'Return to original selection'
                  : 'Preview whole current study'}
              </Button>
            </div>
          </AlertDescription>
        </Alert>
      )}
    </>
  );
}

function treatmentRows(kpi: Kpi | null, effects: ResponseEffects | null) {
  const fit = fitted(effects);
  const factors =
    fit?.factors.filter((factor) => fit.factor_coding[factor].kind === 'categorical') ?? [];
  const treatments = kpi?.treatments ?? [];
  const interval = fit ? percent(1 - fit.test_level) : '';
  return [
    ...treatments.map((row) => ({
      method: kpi ? KPI_STATISTIC_LABELS[kpi.statistic] : '',
      label: row.levels.map((l) => l.factor_name + ' ' + l.level).join(' · '),
      value: row.value,
      format: formatMeasurement,
      unit: kpi && kpiUnit(kpi),
      count: countLabel(row.eligible_count, 'run'),
      interval: null,
    })),
    ...(fit?.cells ?? []).map((row) => {
      const format = intervalFormatter(row);
      return {
        method: 'Effects',
        label: row.levels.map((level, i) => factors[i] + ' ' + level).join(' · ') || 'Model center',
        value: row.estimate,
        format,
        unit: effects?.output_unit?.symbol,
        count: row.run ? countLabel(row.units, 'unit') : 'Predicted',
        interval: `${interval} · ${format(row.low)} to ${format(row.high)}`,
      };
    }),
  ];
}

type ResultProps = Pick<ResultReview, 'kpi' | 'effects'> & { title: string };

function Results({ kpi, effects, title }: ResultProps) {
  const rows = treatmentRows(kpi, effects);
  const fit = fitted(effects);
  return (
    <section className="min-w-0 space-y-2">
      <h3 className="font-medium">{title}</h3>
      <div className="flex flex-wrap gap-2 text-sm">
        {kpi && (
          <Badge variant="outline">
            {kpi.eligible_count} of {countLabel(kpi.candidate_count, 'run')} eligible
          </Badge>
        )}
        {kpi?.block_label && <Badge variant="outline">Block {kpi.block_label}</Badge>}
        {kpi?.sample_role && <Badge variant="outline">{humanizeCode(kpi.sample_role)}</Badge>}
        {effects && (
          <Badge variant="outline">
            {effects.scale === 'log' ? 'Log scale' : 'Raw scale'} ·{' '}
            {fit ? humanizeCode(fit.model) : humanizeCode(effects.outcome)}
          </Badge>
        )}
        {effects?.analysis_plan_revision != null && (
          <Badge variant="outline">Plan revision {effects.analysis_plan_revision}</Badge>
        )}
      </div>
      {rows.length > 0 && (
        <Table variant="bordered" aria-label={title}>
          <TableHeader>
            <TableRow>
              <TableHead>Treatment</TableHead>
              <TableHead className="hidden sm:table-cell">Method</TableHead>
              <TableHead>Value</TableHead>
              <TableHead>Based on</TableHead>
              <TableHead className="hidden sm:table-cell">Confidence interval</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((row, index) => (
              <TableRow key={index}>
                <TableCell className="font-medium whitespace-normal">
                  {row.label}
                  <div className="text-muted-foreground text-xs sm:hidden">{row.method}</div>
                </TableCell>
                <TableCell className="hidden sm:table-cell">{row.method}</TableCell>
                <TableCell className="font-mono font-medium" title={String(row.value ?? '')}>
                  {row.format(row.value, row.unit)}
                  {row.interval && (
                    <div className="text-muted-foreground font-sans text-xs whitespace-normal sm:hidden">
                      {row.interval}
                    </div>
                  )}
                </TableCell>
                <TableCell>{row.count}</TableCell>
                <TableCell className="hidden tabular-nums sm:table-cell">
                  {row.interval ?? '—'}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      {kpi && !kpi.treatments?.length && <div>No complete treatment assignments.</div>}
      {kpi && Object.entries(kpi.exclusions).length > 0 && (
        <div className="text-sm">
          Excluded from summary ·{' '}
          {Object.entries(kpi.exclusions)
            .map(([reason, n]) => humanizeCode(reason) + ' ' + n)
            .join(' · ')}
        </div>
      )}
      {effects && !fit && <EffectsView effects={{ responses: [effects] }} />}
      {effects && fit && (
        <Collapsible>
          <CollapsibleTrigger className="py-1 text-sm font-medium underline underline-offset-4">
            Model, exclusions and analysis choices
          </CollapsibleTrigger>
          <CollapsibleContent>
            <EffectsView effects={{ responses: [effects] }} />
          </CollapsibleContent>
        </Collapsible>
      )}
    </section>
  );
}

export default function ResultComparison({
  review,
  saved,
  switchScope,
}: {
  review: ResultReview;
  saved?: ArtifactMaterializationRead;
  switchScope: () => void;
}) {
  const original = saved && ArtifactPayloadSchema.safeParse(saved.payload).data;
  const savedKpi = original?.kind === 'kpi:v1' ? original : null;
  const savedEffects =
    original?.kind === 'effects:v1' ? (original.response as ResponseEffects) : null;
  const { kpi, effects } = review;
  const savedVersions =
    savedEffects &&
    z
      .record(z.string(), UuidSchema)
      .safeParse(saved?.input_manifest.selection.effects_factor_version_ids).data;
  const changed =
    !review.whole_current &&
    ((savedKpi && changedValue(meansIndex(savedKpi), meansIndex(kpi), (row) => row.value)) ||
      (savedEffects &&
        savedVersions &&
        changedValue(
          effectsIndex(savedEffects, savedVersions),
          effectsIndex(effects, review.effects_factor_version_ids),
          (row) => row.estimate,
          (row) => intervalFormatter(row)(row.estimate)
        )));
  return (
    <div className="min-w-0 space-y-5 text-sm wrap-anywhere">
      <div>
        <h2 className="text-lg font-semibold">{review.response_label}</h2>
        <div className="text-sm">
          {review.experiment_name} · {humanizeCode(review.condition_kind)} conditions
        </div>
      </div>
      <Scope review={review} switchScope={switchScope} />
      {saved && (savedKpi || savedEffects) && (
        <Results
          title={'Saved · ' + formatTimestamp(saved.captured_at)}
          kpi={savedKpi}
          effects={savedEffects}
        />
      )}
      {changed && <Badge variant="outline">Result value changed</Badge>}
      {kpi && (
        <Results
          title={review.whole_current ? 'Current · Whole study' : 'Current · Original selection'}
          kpi={kpi}
          effects={effects}
        />
      )}
      {kpi && effects && (
        <div className="text-muted-foreground text-sm">
          {(kpi.block_label || kpi.sample_role) &&
            'Only the summary uses the block or role filter. '}
          The summary counts each eligible run once. Effects averages grouped responses on the{' '}
          {effects.scale === 'log' ? 'log' : 'raw'} scale and fits one value per independent unit.
        </div>
      )}
      {review.note && <DraftNote note={review.note} review={review} />}
      {review.runs.length > 0 && (
        <ReviewRuns review={review} savedUnits={fitted(savedEffects)?.units} />
      )}
    </div>
  );
}
