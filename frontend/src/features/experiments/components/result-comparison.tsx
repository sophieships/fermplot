import { useState } from 'react';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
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
import { KPI_STATISTIC_LABELS, kpiUnit } from '@/lib/render/kpi-rendering';
import { humanizeCode } from '@/lib/status';
import { ArtifactPayloadSchema } from '@/lib/validation/artifacts.schema';
import { percent } from '../lib/effects-display';
import { EffectsView } from './results-effects';
import { ReviewRuns } from './review-runs';

type Kpi = NonNullable<ResultReview['kpi']>;
type Note = NonNullable<ResultReview['note']>;
type Citation = Exclude<Note['narrative'][number], string>;

function fitted(response: ResponseEffects | null) {
  const fit = response?.fit;
  return fit && 'cells' in fit ? fit : null;
}

function citationText(part: Citation, review: ResultReview) {
  const { kpi, effects } = review;
  const key = JSON.stringify(part.levels);
  const matches =
    part.request === 'means'
      ? kpi?.treatments
          ?.filter((row) => JSON.stringify(row.levels.map((item) => item.level)) === key)
          .map((row) => row[part.field])
      : fitted(effects)
          ?.cells.filter((row) => JSON.stringify(row.levels) === key)
          .map((row) => row[part.field]);
  if (review.whole_current || matches?.length !== 1 || matches[0] == null) return 'Unresolved';
  const unit =
    part.field === 'units' || part.field === 'eligible_count'
      ? null
      : part.request === 'means'
        ? kpi?.unit_symbol
        : effects?.output_unit?.symbol;
  return formatMeasurement(matches[0], unit);
}

function DraftNote({ note, review }: { note: Note; review: ResultReview }) {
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
            {part.levels.join(' / ')} · {humanizeCode(part.field)} · {citationText(part, review)}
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
  const changes = review.changes.map((change) =>
    change.includes('_') ? humanizeCode(change) : change
  );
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
      unit: kpi && kpiUnit(kpi),
      count: countLabel(row.eligible_count, 'run'),
      interval: null,
    })),
    ...(fit?.cells ?? []).map((row) => ({
      method: 'Effects',
      label: row.levels.map((level, i) => factors[i] + ' ' + level).join(' · ') || 'Model center',
      value: row.estimate,
      unit: effects?.output_unit?.symbol,
      count: row.run ? countLabel(row.units, 'unit') : 'Predicted',
      interval:
        interval +
        ' · ' +
        formatMeasurementValue(row.low) +
        ' to ' +
        formatMeasurementValue(row.high),
    })),
  ];
}

function Results({
  kpi,
  effects,
  title,
}: {
  kpi: Kpi | null;
  effects: ResponseEffects | null;
  title: string;
}) {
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
                  {formatMeasurement(row.value, row.unit)}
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
      {effects && fit && <ModelDetails effects={effects} />}
    </section>
  );
}

function ModelDetails({ effects }: { effects: ResponseEffects }) {
  const [open, setOpen] = useState(false);
  return (
    <details onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary className="cursor-pointer py-1 text-sm font-medium">
        Model, exclusions and analysis choices
      </summary>
      {open && <EffectsView effects={{ responses: [effects] }} />}
    </details>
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
  const changed =
    !review.whole_current &&
    ((savedKpi &&
      kpi &&
      savedKpi.treatments?.some((row) => {
        const match = kpi.treatments?.find(
          (current) =>
            current.levels.length === row.levels.length &&
            current.levels.every(
              (item, index) =>
                item.factor_version_id === row.levels[index].factor_version_id &&
                item.level === row.levels[index].level
            )
        );
        return match && match.value !== row.value;
      })) ||
      (savedEffects &&
        effects &&
        JSON.stringify(fitted(savedEffects)?.factors) ===
          JSON.stringify(fitted(effects)?.factors) &&
        fitted(savedEffects)?.cells.some((row) => {
          const match = fitted(effects)?.cells.find(
            (current) => JSON.stringify(current.levels) === JSON.stringify(row.levels)
          );
          return match && match.estimate !== row.estimate;
        })));
  return (
    <div className="min-w-0 space-y-5 text-sm wrap-anywhere">
      <div>
        <h2 className="text-lg font-semibold">{review.response_label}</h2>
        <div className="text-sm">
          {review.experiment_name} ·{' '}
          {review.condition_kind
            ? humanizeCode(review.condition_kind) + ' conditions'
            : 'No treatment conditions'}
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
      {review.runs.length > 0 && <ReviewRuns review={review} />}
    </div>
  );
}
