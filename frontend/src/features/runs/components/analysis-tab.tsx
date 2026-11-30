'use client';

import { useState } from 'react';
import { TablePagination } from '@/components/table-pagination';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { Skeleton } from '@/components/ui/skeleton';
import { GrowthSuggestionCard } from '@/features/runs/components/growth-suggestion-card';
import {
  ANALYSIS_READ_DENIED,
  ANALYSIS_RUN_PAGE_SIZE,
  analysisErrorMessage,
  useRunAnalysisRuns,
} from '@/features/runs/hooks/use-run-analysis';
import { analysisRunLabel } from '@/features/runs/lib/analysis-kinds';
import type { AnalysisRunListItem } from '@/lib/api/endpoints/analysis';
import { countLabel } from '@/lib/count-label';
import { formatTimestamp } from '@/lib/format-timestamp';
import type { DataRevision } from '@/lib/validation/common.schema';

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

interface AnalysisTabProps {
  runId: string;
  dataRevision: DataRevision;
  catalogFingerprint: string;
}

export function AnalysisTab({
  runId,
  dataRevision,
  catalogFingerprint,
}: AnalysisTabProps): React.ReactElement {
  const [historyPage, setHistoryPage] = useState<{ runId: string; offset: number } | null>(null);
  const historyOffset = historyPage?.runId === runId ? historyPage.offset : 0;
  const history = useRunAnalysisRuns(runId, ANALYSIS_RUN_PAGE_SIZE, historyOffset);
  const analysisRuns = history.data?.analysis_runs ?? [];
  const historyTotal = history.data?.total;

  let historyBody: React.ReactNode;
  if (history.isError) {
    historyBody = (
      <div className="space-y-3">
        <p className="text-sm font-medium">Analysis runs could not load.</p>
        <p className="text-sm text-muted-foreground">
          {analysisErrorMessage(history.error, ANALYSIS_READ_DENIED)}
        </p>
        <Button variant="outline" size="sm" onClick={() => void history.refetch()}>
          Try again
        </Button>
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
      <ul className="divide-y" data-testid="analysis-run-history">
        {analysisRuns.map((analysisRun) => {
          const warnings = analysisRun.warnings ?? [];
          return (
            <li key={analysisRun.id} className="space-y-1 py-3 first:pt-0 last:pb-0">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
                <span className="font-medium">{analysisRunLabel(analysisRun)}</span>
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
            </li>
          );
        })}
      </ul>
    );
  }

  return (
    <div className="space-y-6" data-testid="run-analysis-tab">
      <GrowthSuggestionCard
        runId={runId}
        dataRevision={dataRevision}
        catalogFingerprint={catalogFingerprint}
      />

      <Card>
        <CardHeader>
          <CardTitle>Analysis runs</CardTitle>
        </CardHeader>
        <CardContent className="space-y-3">
          {historyBody}
          {historyTotal !== undefined && (
            <TablePagination
              offset={historyOffset}
              limit={ANALYSIS_RUN_PAGE_SIZE}
              total={historyTotal}
              onOffsetChange={(offset) => setHistoryPage({ runId, offset })}
              label="Analysis run pages"
            />
          )}
        </CardContent>
      </Card>
    </div>
  );
}
