'use client';

import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { AnalysisTab } from '@/features/runs/components/analysis-tab';
import { AssaysTab } from '@/features/runs/components/assays-tab';
import { CurationPanel } from '@/features/runs/components/curation-panel';
import { DataTab } from '@/features/runs/components/data-tab';
import { EventsTab } from '@/features/runs/components/events-tab';
import { MappingReviewPanel } from '@/features/runs/components/mapping-review-panel';
import { OverviewTab } from '@/features/runs/components/overview-tab';
import { useRunTabCounts } from '@/features/runs/hooks/use-run-tab-counts';
import { parseRunTab, type RunTab } from '@/features/runs/lib/run-detail-tabs';
import type { RunDetail, RunEventSummary } from '@/lib/validation/runs.schema';
import type { DataRevision } from '@/lib/validation/common.schema';

/**
 * Underline tabs, per Direction C: the rail is `--border`, the rest `--muted-foreground`,
 * and the active tab is `--foreground` over a 2px `--primary` underline.
 *
 * Applied here rather than in `components/ui/tabs.tsx`, which four other surfaces still
 * render in its segmented form — one underline variant for the whole product is a
 * design-system change, not a run-detail one.
 */
const TAB_LIST_CLASS = 'h-auto w-max justify-start gap-5 rounded-none bg-transparent p-0';
const TAB_TRIGGER_CLASS = [
  'relative h-9 flex-none rounded-none border-0 bg-transparent px-0 pb-2 shadow-none',
  'text-muted-foreground data-[state=active]:bg-transparent data-[state=active]:shadow-none',
  'data-[state=active]:text-foreground',
  // The underline is drawn on the trigger, not the list, so it tracks a tab that scrolls.
  'after:absolute after:inset-x-0 after:-bottom-px after:h-0.5 after:bg-transparent',
  'data-[state=active]:after:bg-primary',
].join(' ');

interface RunTabsProps {
  run: RunDetail;
  activeTab: RunTab;
  onTabChange: (tab: RunTab) => void;
  /** The run's events; the Data tab draws them as markers on every panel. */
  events?: readonly RunEventSummary[];
  onRunDataChanged: (dataRevision?: DataRevision) => void;
}

/**
 * A count beside a tab label, or nothing while it is unknown.
 *
 * Mono, so the tab bar reports "26 assays, 23 mappings, 4 events" as figures rather than
 * as more label. Zero is worth printing — "no assays on this run" is an answer.
 */
function TabCount({ value }: { value: number | undefined }) {
  if (value === undefined) return null;
  return <span className="font-mono text-xs tabular-nums text-muted-foreground">{value}</span>;
}

/**
 * The run's secondary information, as tabs rather than a right inspector.
 *
 * A 320–400px inspector costs the panel grid a whole column at 1440 and all of it at 1024,
 * and assays, quality, mappings and events are read in bursts rather than held open while
 * plotting. The counts are what pays for that: the strip answers "how many" without being
 * opened.
 */
export function RunTabs({ run, activeTab, onTabChange, events, onRunDataChanged }: RunTabsProps) {
  const counts = useRunTabCounts(run.id);

  return (
    <Tabs
      value={activeTab}
      // Radix hands back a bare string; parsing it means `?tab=` can only ever be written
      // with a member of the union.
      onValueChange={(value) => onTabChange(parseRunTab(value))}
      className="min-w-0"
    >
      <div className="w-full overflow-x-auto border-b" data-testid="run-detail-tabs-scroll">
        <TabsList className={TAB_LIST_CLASS}>
          <TabsTrigger value="overview" className={TAB_TRIGGER_CLASS}>
            Overview
          </TabsTrigger>
          <TabsTrigger value="data" className={TAB_TRIGGER_CLASS}>
            Data
          </TabsTrigger>
          <TabsTrigger value="analysis" className={TAB_TRIGGER_CLASS}>
            Analysis
          </TabsTrigger>
          <TabsTrigger value="assays" className={TAB_TRIGGER_CLASS}>
            Assays
            <TabCount value={counts.assays} />
          </TabsTrigger>
          {/* No count: the Quality tab's flags come from `/runs/{id}/curation-actions`,
              which has no limit parameter, so a number here would cost the tab's whole
              read on every page load. */}
          <TabsTrigger value="quality" className={TAB_TRIGGER_CLASS}>
            Quality
          </TabsTrigger>
          <TabsTrigger value="mappings" className={TAB_TRIGGER_CLASS}>
            Mappings
            <TabCount value={counts.mappings} />
          </TabsTrigger>
          <TabsTrigger value="events" className={TAB_TRIGGER_CLASS}>
            Events
            <TabCount value={events?.length} />
          </TabsTrigger>
        </TabsList>
      </div>
      <TabsContent value="overview" className="mt-4 min-w-0">
        <OverviewTab run={run} />
      </TabsContent>
      <TabsContent value="data" className="mt-4 min-w-0">
        <DataTab
          runId={run.id}
          dataRevision={run.data_revision}
          events={events}
          runStartTsUtc={run.run_start_ts_utc}
          onDataRevisionObserved={onRunDataChanged}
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
