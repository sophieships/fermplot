import { lazy, Suspense, useState } from 'react';
import { AnalysisRunSummary } from '@/components/analysis-run-summary';
import { LoadError } from '@/components/load-error';
import { TablePagination } from '@/components/table-pagination';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { Skeleton } from '@/components/ui/skeleton';
import { StudyResponseClosureCards } from '@/features/runs/components/closure-distribution-card';
import {
  ANALYSIS_READ_DENIED,
  ANALYSIS_RUN_PAGE_SIZE,
  isAnalysisReadDenied,
  useRunAnalysisRuns,
} from '@/features/runs/hooks/use-run-analysis';
import type { AnalysisRunListItem } from '@/lib/api/endpoints/analysis';
import { countLabel } from '@/lib/count-label';
import { formatTimestamp } from '@/lib/format-timestamp';
import type { DataRevision } from '@/lib/validation/common.schema';
import { RunQuantities } from './run-quantities';

const RunScalePanel = lazy(() => import('./run-scale'));

// Index keys: warnings carry no id and code+message can be byte-identical. The list is
// never reordered or filtered here.
function WarningDisclosure({
  warnings,
  idPrefix,
}: {
  warnings: NonNullable<AnalysisRunListItem['warnings']>;
  idPrefix: string;
}): React.ReactElement {
  return (
    <Collapsible>
      <CollapsibleTrigger className="text-sm underline underline-offset-4">
        {countLabel(warnings.length, 'warning')}
      </CollapsibleTrigger>
      <CollapsibleContent>
        <ul className="mt-1 space-y-1 text-sm text-muted-foreground">
          {warnings.map((warning, index) => (
            // Nothing else identifies a warning; see WarningDisclosure's docstring.
            <li key={`${idPrefix}-${index}`}>
              <span className="font-mono text-xs">{warning.code}</span> {warning.message}
            </li>
          ))}
        </ul>
      </CollapsibleContent>
    </Collapsible>
  );
}

function AnalysisHistory({ runId, olderThan }: { runId: string; olderThan?: string }) {
  const [historyPage, setHistoryPage] = useState<{ runId: string; offset: number } | null>(null);
  const historyOffset = historyPage?.runId === runId ? historyPage.offset : 0;
  const history = useRunAnalysisRuns(
    runId,
    ANALYSIS_RUN_PAGE_SIZE,
    historyOffset,
    olderThan ? { older_than: olderThan } : { group_responses: true }
  );
  const analysisRuns = history.data?.analysis_runs ?? [];
  const historyTotal = history.data?.total;

  let historyBody: React.ReactNode;
  if (history.isError && isAnalysisReadDenied(history.error)) {
    historyBody = <p className="text-sm text-muted-foreground">{ANALYSIS_READ_DENIED}</p>;
  } else if (history.isError) {
    historyBody = (
      <div className="space-y-3">
        <LoadError error={history.error} onRetry={() => void history.refetch()} />
        {historyOffset > 0 && (
          <Button variant="outline" size="sm" onClick={() => setHistoryPage(null)}>
            Back to the first page
          </Button>
        )}
      </div>
    );
  } else if (history.isPending) {
    // Not isLoading: a paused (offline) query with no data reports isLoading false and the
    // card would claim the run has no analysis runs.
    historyBody = <Skeleton className="h-9 w-full" />;
  } else if (analysisRuns.length === 0) {
    historyBody = <p className="text-sm text-muted-foreground">No analysis runs recorded yet.</p>;
  } else {
    historyBody = (
      <ul className="divide-y" data-testid={olderThan ? undefined : 'analysis-run-history'}>
        {analysisRuns.map((analysisRun) => {
          const warnings = analysisRun.warnings ?? [];
          const olderCount = analysisRun.older_execution_count;
          return (
            <li key={analysisRun.id} className="space-y-1 py-3 first:pt-0 last:pb-0">
              <AnalysisRunSummary analysis={analysisRun} />
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
                <Badge variant="outline">
                  {analysisRun.status === 'completed' ? 'completed' : 'Unknown status'}
                </Badge>
                <span className="text-muted-foreground">
                  {formatTimestamp(analysisRun.created_at)}
                </span>
                {analysisRun.quality_filter && analysisRun.quality_filter.length > 0 && (
                  <span className="text-muted-foreground">
                    quality {analysisRun.quality_filter.join(', ')}
                  </span>
                )}
              </div>
              {warnings.length > 0 && (
                <WarningDisclosure warnings={warnings} idPrefix={analysisRun.id} />
              )}
              {!olderThan && olderCount > 0 && (
                <Collapsible>
                  <CollapsibleTrigger className="min-h-6 text-sm underline underline-offset-4">
                    {countLabel(olderCount, 'older execution')}
                  </CollapsibleTrigger>
                  <CollapsibleContent className="mt-1 space-y-3 border-s pl-3">
                    <AnalysisHistory runId={runId} olderThan={analysisRun.id} />
                  </CollapsibleContent>
                </Collapsible>
              )}
            </li>
          );
        })}
      </ul>
    );
  }

  const content = (
    <>
      {historyBody}
      {historyTotal !== undefined && (
        <TablePagination
          offset={historyOffset}
          limit={ANALYSIS_RUN_PAGE_SIZE}
          total={historyTotal}
          onOffsetChange={(offset) => setHistoryPage({ runId, offset })}
          label={olderThan ? 'Older execution pages' : 'Analysis run pages'}
        />
      )}
    </>
  );
  if (olderThan) return content;

  return (
    <Card>
      <CardHeader>
        <CardTitle>Analysis runs</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">{content}</CardContent>
    </Card>
  );
}

interface AnalysisTabProps {
  canEdit?: boolean;
  runId: string;
  dataRevision: DataRevision;
  catalogFingerprint: string;
}

export function AnalysisTab({
  canEdit = false,
  runId,
  dataRevision,
  catalogFingerprint,
}: AnalysisTabProps): React.ReactElement {
  const latest = useRunAnalysisRuns(runId, ANALYSIS_RUN_PAGE_SIZE, 0, { group_responses: true });
  return (
    <div className="space-y-6" data-testid="run-analysis-tab">
      <RunQuantities
        key={dataRevision + catalogFingerprint}
        canEdit={canEdit}
        runId={runId}
        dataRevision={dataRevision}
        catalogFingerprint={catalogFingerprint}
      />

      <Suspense>
        <RunScalePanel
          runId={runId}
          canEdit={canEdit}
          dataRevision={dataRevision}
          catalogFingerprint={catalogFingerprint}
        />
      </Suspense>
      {!latest.isError &&
        latest.data?.analysis_runs.map((analysis) => (
          <StudyResponseClosureCards key={analysis.id} analysis={analysis} />
        ))}
      <AnalysisHistory runId={runId} />
    </div>
  );
}
