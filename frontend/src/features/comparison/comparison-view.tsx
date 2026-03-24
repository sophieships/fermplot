'use client';

import { IconArrowsJoin, IconChartLine, IconClock, IconX } from '@tabler/icons-react';
import { useCallback, useEffect, useState } from 'react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Toggle } from '@/components/ui/toggle';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { logError } from '@/lib/error-utils';
import type { RunSummary } from '@/lib/validation/runs.schema';
import { useComparisonParams } from './hooks/use-comparison-params';

function RunSelectorRow({
  run,
  isSelected,
  onToggle,
}: {
  run: RunSummary;
  isSelected: boolean;
  onToggle: (id: string) => void;
}) {
  return (
    <label
      data-testid="run-selector-row"
      className="flex items-center gap-2 px-3 py-2 rounded-md hover:bg-muted/50 cursor-pointer min-w-0"
    >
      <input
        type="checkbox"
        checked={isSelected}
        onChange={() => onToggle(String(run.id))}
        className="shrink-0"
      />
      <span className="text-sm font-medium truncate">{run.name}</span>
      {run.status && (
        <Badge variant="outline" className="text-xs shrink-0">
          {run.status}
        </Badge>
      )}
    </label>
  );
}

export default function ComparisonView() {
  const { selectedRunIds, selectedMetrics, alignmentMode, addRun, removeRun, setAlignmentMode } =
    useComparisonParams();

  const [allRuns, setAllRuns] = useState<RunSummary[]>([]);
  const [search, setSearch] = useState('');
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  const loadRuns = useCallback(async () => {
    setLoadError(null);
    setLoading(true);
    try {
      const response = await runsAPI.list();
      setAllRuns(response.runs ?? []);
    } catch (err) {
      logError(err, { context: 'ComparisonView.loadRuns' });
      setLoadError(err instanceof Error ? err.message : 'Failed to load runs');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadRuns();
  }, [loadRuns]);

  const filteredRuns = allRuns.filter((run) =>
    run.name.toLowerCase().includes(search.toLowerCase())
  );

  const selectedRuns = allRuns.filter((run) => selectedRunIds.includes(String(run.id)));

  const toggleRun = useCallback(
    (runId: string) => {
      if (selectedRunIds.includes(runId)) {
        removeRun(runId);
      } else {
        addRun(runId);
      }
    },
    [selectedRunIds, addRun, removeRun]
  );

  return (
    <div className="px-4 lg:px-6 2xl:px-8 py-4 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold">Compare Runs</h1>
          <p className="text-sm text-muted-foreground mt-1">
            Select runs and metrics to compare side-by-side
          </p>
        </div>

        <div className="flex items-center gap-2">
          <span className="text-sm text-muted-foreground">Time axis:</span>
          <div
            className="flex items-center gap-1 border rounded-md p-0.5"
            data-testid="alignment-toggle"
          >
            <Toggle
              pressed={alignmentMode === 'absolute'}
              onPressedChange={() => setAlignmentMode('absolute')}
              size="sm"
              aria-label="Absolute time"
            >
              <IconClock className="h-4 w-4 mr-1" />
              Absolute
            </Toggle>
            <Toggle
              pressed={alignmentMode === 'relative'}
              onPressedChange={() => setAlignmentMode('relative')}
              size="sm"
              aria-label="Relative time"
            >
              <IconArrowsJoin className="h-4 w-4 mr-1" />
              Relative
            </Toggle>
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <Card className="lg:col-span-1">
          <CardHeader className="pb-3">
            <CardTitle className="text-base">Select Runs</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            <Input
              placeholder="Search runs..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              data-testid="run-search-input"
            />

            {loadError ? (
              <div className="flex flex-col items-center gap-2 py-4 text-center">
                <p className="text-sm text-destructive">{loadError}</p>
                <Button variant="outline" size="sm" onClick={loadRuns}>
                  Retry
                </Button>
              </div>
            ) : loading ? (
              <div className="flex justify-center py-6">
                <div className="h-5 w-5 animate-spin rounded-full border-2 border-muted-foreground border-t-transparent" />
              </div>
            ) : (
              <fieldset
                className="max-h-72 overflow-y-auto space-y-0.5 border-0 p-0 m-0 min-w-0"
                aria-label="Available runs"
              >
                {filteredRuns.length === 0 ? (
                  <p className="text-sm text-muted-foreground text-center py-4">
                    {search ? 'No runs match your search' : 'No runs available'}
                  </p>
                ) : (
                  filteredRuns.map((run) => (
                    <RunSelectorRow
                      key={run.id}
                      run={run}
                      isSelected={selectedRunIds.includes(String(run.id))}
                      onToggle={toggleRun}
                    />
                  ))
                )}
              </fieldset>
            )}
          </CardContent>
        </Card>

        <div className="lg:col-span-2 space-y-4">
          {selectedRuns.length > 0 && (
            <div className="flex flex-wrap gap-2" data-testid="selected-runs-chips">
              {selectedRuns.map((run) => (
                <Badge
                  key={run.id}
                  variant="secondary"
                  className="flex items-center gap-1 pr-1"
                  data-testid={`selected-run-chip-${run.id}`}
                >
                  {run.name}
                  <button
                    type="button"
                    onClick={() => removeRun(String(run.id))}
                    aria-label={`Remove ${run.name}`}
                    className="ml-1 rounded-sm hover:bg-muted"
                  >
                    <IconX className="h-3 w-3" />
                  </button>
                </Badge>
              ))}
            </div>
          )}

          {selectedMetrics.length > 0 && (
            <div className="flex flex-wrap gap-2" data-testid="selected-metrics-chips">
              {selectedMetrics.map((metric) => (
                <Badge key={metric} variant="outline" className="text-xs">
                  {metric}
                </Badge>
              ))}
            </div>
          )}

          <Card className="min-h-64">
            <CardContent className="flex flex-col items-center justify-center h-64 text-center text-muted-foreground">
              <IconChartLine className="h-12 w-12 mb-3 opacity-30" />
              {selectedRunIds.length === 0 ? (
                <p className="text-sm">Select runs from the panel to begin comparison</p>
              ) : (
                <p className="text-sm">Chart visualization coming soon</p>
              )}
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  );
}
