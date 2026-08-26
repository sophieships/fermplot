'use client';

import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { AnalysisTab } from '@/features/runs/components/analysis-tab';
import { AssaysTab } from '@/features/runs/components/assays-tab';
import { CurationPanel } from '@/features/runs/components/curation-panel';
import { DataTab } from '@/features/runs/components/data-tab';
import { EventsTab } from '@/features/runs/components/events-tab';
import { MappingReviewPanel } from '@/features/runs/components/mapping-review-panel';
import { OverviewTab } from '@/features/runs/components/overview-tab';
import { parseRunTab, type RunTab } from '@/features/runs/lib/run-detail-tabs';
import type { RunDetail, RunEventSummary } from '@/lib/validation/runs.schema';

interface RunTabsProps {
  run: RunDetail;
  activeTab: RunTab;
  onTabChange: (tab: RunTab) => void;
  /** The run's events; the Data tab draws them as markers on every panel. */
  events?: readonly RunEventSummary[];
  /** Bumped when a curation or assay write changed what the Data tab would plot. */
  dataRefreshKey: number;
  onRunDataChanged: () => void;
}

/**
 * The run's secondary information, as tabs rather than a right inspector.
 *
 * A 320–400px inspector costs the panel grid a whole column at 1440 and all of it at 1024,
 * and this information is read in bursts rather than held open while plotting.
 */
export function RunTabs({
  run,
  activeTab,
  onTabChange,
  events,
  dataRefreshKey,
  onRunDataChanged,
}: RunTabsProps) {
  return (
    <Tabs
      value={activeTab}
      // Radix hands back a bare string; parsing it means `?tab=` can only ever be written
      // with a member of the union.
      onValueChange={(value) => onTabChange(parseRunTab(value))}
      className="min-w-0"
    >
      <div className="w-full overflow-x-auto pb-1" data-testid="run-detail-tabs-scroll">
        <TabsList className="w-max">
          <TabsTrigger value="overview" className="flex-none">
            Overview
          </TabsTrigger>
          <TabsTrigger value="data" className="flex-none">
            Data
          </TabsTrigger>
          <TabsTrigger value="analysis" className="flex-none">
            Analysis
          </TabsTrigger>
          <TabsTrigger value="assays" className="flex-none">
            Assays
          </TabsTrigger>
          <TabsTrigger value="quality" className="flex-none">
            Quality
          </TabsTrigger>
          <TabsTrigger value="mappings" className="flex-none">
            Mappings
          </TabsTrigger>
          <TabsTrigger value="events" className="flex-none">
            Events
          </TabsTrigger>
        </TabsList>
      </div>
      <TabsContent value="overview" className="mt-4 min-w-0">
        <OverviewTab run={run} />
      </TabsContent>
      <TabsContent value="data" className="mt-4 min-w-0">
        <DataTab
          runId={run.id}
          refreshKey={dataRefreshKey}
          events={events}
          runStartTsUtc={run.run_start_ts_utc}
        />
      </TabsContent>
      <TabsContent value="analysis" className="mt-4 min-w-0">
        <AnalysisTab key={run.id} runId={run.id} />
      </TabsContent>
      <TabsContent value="assays" className="mt-4 min-w-0">
        <AssaysTab key={run.id} runId={run.id} onAssaysChanged={onRunDataChanged} />
      </TabsContent>
      <TabsContent value="quality" className="mt-4 min-w-0">
        <CurationPanel runId={run.id} onRunDataChanged={onRunDataChanged} />
      </TabsContent>
      <TabsContent value="mappings" className="mt-4 min-w-0">
        <MappingReviewPanel runId={run.id} />
      </TabsContent>
      <TabsContent value="events" className="mt-4 min-w-0">
        <EventsTab key={run.id} runId={run.id} />
      </TabsContent>
    </Tabs>
  );
}
