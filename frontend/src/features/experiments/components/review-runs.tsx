import { Link } from '@tanstack/react-router';
import { useState } from 'react';
import { Button } from '@/components/ui/button';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import type { ResultReview } from '@/lib/api/endpoints/artifacts';
import type { EffectsFit } from '@/lib/api/endpoints/study-results';
import { countLabel } from '@/lib/count-label';
import { formatMeasurement } from '@/lib/format-measurement';
import { humanizeCode } from '@/lib/status';
import { ResponseHistory } from './response-history';

type Run = ResultReview['runs'][number];
type RunProps = { review: ResultReview; savedUnits?: EffectsFit['units'] };

export function ReviewRuns({ review, savedUnits }: RunProps) {
  const [history, setHistory] = useState<Run | null>(null);
  const { kpi, effects } = review;
  const fit = effects?.fit;
  const units = fit && 'units' in fit ? fit.units : [];
  const contributors = new Map(kpi?.contributors.map((item) => [item.run_id, item]));
  const groups = new Map(
    kpi?.treatments?.flatMap((row) =>
      row.run_ids.map((id) => [id, row.levels.map((level) => level.level).join(' / ')] as const)
    )
  );
  const byRun = new Map(units.flatMap((unit) => unit.run_ids.map((id) => [id, unit] as const)));
  const names = new Map(review.runs.map((row) => [row.run_id, row.name]));
  return (
    <section className="min-w-0 space-y-2">
      <h3 className="font-medium">
        Run evidence · {countLabel(review.runs.length, 'run')}
        {units.length > 0 && ' · ' + countLabel(units.length, 'fitted unit')}
      </h3>
      <Table variant="bordered" aria-label="Run evidence">
        <TableHeader>
          <TableRow>
            <TableHead>Run</TableHead>
            <TableHead>Treatment</TableHead>
            <TableHead>Run value</TableHead>
            <TableHead>Replicate declaration</TableHead>
            {units.length > 0 && (
              <TableHead>{effects?.scale === 'log' ? 'Unit value (log)' : 'Unit value'}</TableHead>
            )}
            <TableHead>Evidence</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {review.runs.map((row) => {
            const unit = byRun.get(row.run_id);
            const prior = savedUnits?.find((item) => item.run_ids.includes(row.run_id))?.run_ids;
            const contributor = contributors.get(row.run_id);
            return (
              <TableRow key={row.run_id}>
                <TableCell className="max-w-52 whitespace-normal">
                  <Link
                    to="/runs/$id"
                    params={{ id: row.run_id }}
                    className="text-primary underline underline-offset-4"
                  >
                    {row.name}
                  </Link>
                  {row.changes.length > 0 && (
                    <div className="text-warning text-xs">Changed · {row.changes.join(', ')}</div>
                  )}
                </TableCell>
                <TableCell>
                  {groups.get(row.run_id) ?? '—'}
                  {row.role && row.role !== 'treatment' && <div>{humanizeCode(row.role)}</div>}
                  {row.block && <div>Block {row.block}</div>}
                </TableCell>
                <TableCell>
                  {contributor
                    ? formatMeasurement(contributor.value, kpi?.unit_symbol)
                    : humanizeCode(row.exclusion ?? 'unavailable')}
                  {row.reasons.length > 0 && (
                    <div className="text-muted-foreground text-xs">
                      {row.reasons.map(humanizeCode).join(', ')}
                    </div>
                  )}
                </TableCell>
                <TableCell>
                  {row.replicate ? humanizeCode(row.replicate) : 'Unplanned'}
                  {row.group && ' · ' + row.group}
                  {prior && unit && prior.toSorted().join() !== unit.run_ids.toSorted().join() && (
                    <div className="text-warning max-w-60 text-xs whitespace-normal">
                      Fitted unit changed · Saved with{' '}
                      {prior.map((id) => names.get(id) ?? id).join(', ')}
                    </div>
                  )}
                  {row.draft_declaration && (
                    <div className="text-muted-foreground text-xs">
                      Draft · {humanizeCode(row.draft_declaration.kind)}{' '}
                      {row.draft_declaration.group}
                    </div>
                  )}
                </TableCell>
                {units.length > 0 && (
                  <TableCell>
                    {unit
                      ? formatMeasurement(
                          unit.response,
                          effects?.scale === 'raw' ? effects.output_unit?.symbol : null
                        )
                      : 'Outside fit'}
                    {unit && unit.value_count > 1 && (
                      <div className="text-muted-foreground text-xs">
                        {countLabel(unit.value_count, 'value')} in one unit
                      </div>
                    )}
                  </TableCell>
                )}
                <TableCell>
                  {row.analysis_result_id ? (
                    <details>
                      <summary className="cursor-pointer py-1">Trace</summary>
                      <div className="w-48 space-y-1 text-xs whitespace-normal">
                        {row.original_analysis_run_id &&
                          row.original_analysis_run_id !== row.analysis_run_id && (
                            <div>Original execution · {row.original_analysis_run_id}</div>
                          )}
                        <div>Reviewed execution · {row.analysis_run_id}</div>
                        <div>Result · {row.analysis_result_id}</div>
                        <div>Inputs · {row.input_manifest_id ?? 'Unavailable'}</div>
                        <Button size="sm" variant="outline" onClick={() => setHistory(row)}>
                          Response history
                        </Button>
                      </div>
                    </details>
                  ) : (
                    'No retained result'
                  )}
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
      {history && (
        <ResponseHistory
          experimentId={review.experiment_id}
          target={{
            runId: history.run_id,
            runName: history.name,
            originalExecutionId: history.original_analysis_run_id,
            reviewedExecutionId: history.analysis_run_id,
            responseId: review.response_id,
            responseLabel: review.response_label,
          }}
          onClose={() => setHistory(null)}
        />
      )}
    </section>
  );
}
