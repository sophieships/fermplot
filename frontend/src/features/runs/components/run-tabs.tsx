'use client';

import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { AnalysisTab } from '@/features/runs/components/analysis-tab';
import { AssaysTab } from '@/features/runs/components/assays-tab';
import { CurationPanel } from '@/features/runs/components/curation-panel';
import { DataSourcesPanel } from '@/features/runs/components/data-sources-panel';
import { DataTab } from '@/features/runs/components/data-tab';
import { EventsTab } from '@/features/runs/components/events-tab';
import { MappingReviewPanel } from '@/features/runs/components/mapping-review-panel';
import { OverviewTab } from '@/features/runs/components/overview-tab';
import { useRunTabCounts } from '@/features/runs/hooks/use-run-tab-counts';
import { parseRunTab, type RunTab } from '@/features/runs/lib/run-detail-tabs';
import type { DataRevision } from '@/lib/validation/common.schema';
import type { RunDetail, RunEventSummary } from '@/lib/api/endpoints/runs';

// The rail (`border-b`) lives on the list, inside the scroll container, not on the
// container itself. `overflow-x: auto` on the wrapper forces `overflow-y` to `auto` as well
// (per the CSS Overflow spec, `visible` on one axis computes to `auto` when the other is not), and the
// active underline's `-bottom-px` reaches 1px past the trigger to sit over the rail. With the
// rail on the wrapper that pixel was scrollable overflow, and on any platform with classic
// scrollbars the strip grew a vertical scrollbar. `min-w-full` keeps the rail spanning the
// wrapper when the tabs are narrower than it.
const TAB_LIST_CLASS =
  'h-auto w-max min-w-full justify-start gap-5 rounded-none border-b bg-transparent p-0';
const TAB_TRIGGER_CLASS = [
  'relative h-9 flex-none rounded-none border-0 bg-transparent px-0 pb-2 shadow-none',
  'text-muted-foreground data-[state=active]:bg-transparent data-[state=active]:shadow-none',
  'data-[state=active]:text-foreground',
  'after:absolute after:inset-x-0 after:-bottom-px after:h-0.5 after:bg-transparent',
  'data-[state=active]:after:bg-primary',
].join(' ');

interface RunTabsProps {
  run: RunDetail;
  activeTab: RunTab;
  onTabChange: (tab: RunTab) => void;
  events?: readonly RunEventSummary[];
  onRunDataChanged: (dataRevision?: DataRevision, catalogFingerprint?: string) => void;
}

function TabCount({ value }: { value: number | undefined }) {
  if (value === undefined) return null;
  return <span className="font-mono text-xs tabular-nums text-muted-foreground">{value}</span>;
}

export function RunTabs({ run, activeTab, onTabChange, events, onRunDataChanged }: RunTabsProps) {
  const counts = useRunTabCounts(run.id);

  return (
    <Tabs
      value={activeTab}
      onValueChange={(value) => {
        const tab = parseRunTab(value);
        if (tab) onTabChange(tab);
      }}
      className="min-w-0"
    >
      <div className="w-full overflow-x-auto" data-testid="run-detail-tabs-scroll">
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
          runName={run.name}
          catalogFingerprint={run.catalog_fingerprint}
          serverRelease={run.server_release}
          onDataRevisionObserved={onRunDataChanged}
        />
      </TabsContent>
      <TabsContent value="analysis" className="mt-4 min-w-0">
        <AnalysisTab
          key={run.id}
          runId={run.id}
          dataRevision={run.data_revision}
          catalogFingerprint={run.catalog_fingerprint}
        />
      </TabsContent>
      <TabsContent value="assays" className="mt-4 min-w-0">
        <AssaysTab key={run.id} runId={run.id} onAssaysChanged={onRunDataChanged} />
      </TabsContent>
      <TabsContent value="quality" className="mt-4 min-w-0">
        <CurationPanel runId={run.id} onRunDataChanged={onRunDataChanged} />
      </TabsContent>
      <TabsContent value="mappings" className="mt-4 min-w-0 space-y-6">
        <DataSourcesPanel key={run.id} runId={run.id} onRunDataChanged={onRunDataChanged} />
        <MappingReviewPanel runId={run.id} />
      </TabsContent>
      <TabsContent value="events" className="mt-4 min-w-0">
        <EventsTab key={run.id} runId={run.id} dataRevision={run.data_revision} />
      </TabsContent>
    </Tabs>
  );
}
