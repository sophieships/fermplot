import { Link } from '@tanstack/react-router';
import { Button } from '@/components/ui/button';
import type { PreparedStudy } from '@/lib/api/endpoints/study-results';
import {
  matrixEmptyMessage,
  matrixFilterCoverageText,
  matrixFilterExclusionReason,
} from '@/lib/results-display';
import type { ResponseHistoryTarget } from './response-history';

export function MatrixFilterReport({
  study,
  onHistory,
}: {
  study: PreparedStudy;
  onHistory: (target: ResponseHistoryTarget) => void;
}) {
  const coverage = study.filter_coverage;
  const filter = study.selection.value_filter;
  const response =
    filter?.kind === 'response'
      ? study.responses.find(({ id }) => id === filter.response_id)
      : undefined;
  return (
    <>
      {coverage && (
        <p role="status" className="text-muted-foreground text-sm">
          {matrixFilterCoverageText(study.filtered_runs ?? 0, coverage)}
        </p>
      )}
      {study.rows.length === 0 && (
        <p className="text-muted-foreground rounded-md border p-6 text-sm">
          {matrixEmptyMessage(study)}
        </p>
      )}
      {coverage && coverage.exclusions.length > 0 && (
        <details className="rounded-md border px-3 py-2 text-sm">
          <summary className="cursor-pointer font-medium">Runs not evaluable</summary>
          <ul aria-label="Runs not evaluable" className="mt-2 divide-y">
            {coverage.exclusions.map(({ run_id, run_name, reason }) => (
              <li key={run_id} className="flex flex-wrap items-baseline gap-x-3 py-2 break-words">
                <Link
                  to="/runs/$id"
                  params={{ id: run_id }}
                  className="text-primary underline underline-offset-4"
                >
                  {run_name}
                </Link>
                <span className="text-muted-foreground">
                  {matrixFilterExclusionReason(reason, study)}
                </span>
                {response && (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    aria-label={`History and changes for ${run_name}`}
                    onClick={() =>
                      onHistory({
                        runId: run_id,
                        runName: run_name,
                        responseId: response.id,
                        responseLabel: response.label,
                      })
                    }
                  >
                    History &amp; changes
                  </Button>
                )}
              </li>
            ))}
          </ul>
        </details>
      )}
    </>
  );
}
