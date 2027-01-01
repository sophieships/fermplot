import { Skeleton } from '@/components/ui/skeleton';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { DataTab } from '@/features/runs/components/data-tab';
import { EventsTab } from '@/features/runs/components/events-tab';
import { FlaggedPointsPanel } from '@/features/runs/components/flagged-points-panel';
import { MappingReviewPanel } from '@/features/runs/components/mapping-review-panel';
import { OverviewTab } from '@/features/runs/components/overview-tab';
import { useMappingReprocess } from '@/features/runs/hooks/use-mapping-reprocess';
import { useRunPlotParams } from '@/features/runs/hooks/use-run-plot-params';
import { useRunTabCounts } from '@/features/runs/hooks/use-run-tab-counts';
import { parseRunTab, type RunTab } from '@/features/runs/lib/run-detail-tabs';
import type { KindedRunEventSummary, RunDetail } from '@/lib/api/endpoints/runs';
import { dynamic } from '@/lib/dynamic';
import type { DataRevision } from '@/lib/validation/common.schema';
import { permitsWorkspaceWrite } from '@/lib/workspace-role';

const loading = () => <Skeleton className="h-40 w-full" />;
const AnalysisTab = dynamic(() => import('./analysis-tab').then((m) => m.AnalysisTab), { loading });
const AssaysTab = dynamic(() => import('./assays-tab').then((m) => m.AssaysTab), { loading });
const CurationPanel = dynamic(() => import('./curation-panel').then((m) => m.CurationPanel), {
  loading,
});
const DataSourcesPanel = dynamic(
  () => import('./data-sources-panel').then((m) => m.DataSourcesPanel),
  { loading }
);

interface RunTabsProps {
  run: RunDetail;
  activeTab: RunTab;
  workspaceRole?: string;
  onTabChange: (tab: RunTab) => void;
  events?: readonly KindedRunEventSummary[];
  onRunDataChanged: (dataRevision?: DataRevision, catalogFingerprint?: string) => void;
}

function TabCount({ value }: { value: number | undefined }) {
  if (value === undefined) return null;
  return <span className="font-mono text-xs tabular-nums text-muted-foreground">{value}</span>;
}

export function RunTabs({
  run,
  activeTab,
  onTabChange,
  events,
  onRunDataChanged,
  workspaceRole,
}: RunTabsProps) {
  const counts = useRunTabCounts(run.id);
  const review = useMappingReprocess(run.id, onRunDataChanged);
  const { pointCell } = useRunPlotParams();

  return (
    <Tabs
      value={activeTab}
      onValueChange={(value) => {
        const tab = parseRunTab(value);
        if (tab) onTabChange(tab);
      }}
      className="min-w-0"
    >
      {/* The rail (the underline list's `border-b`) lives on the list, inside the scroll
          container, not on the container itself. `overflow-x: auto` on the wrapper forces
          `overflow-y` to `auto` as well (per the CSS Overflow spec, `visible` on one axis computes
          to `auto` when the other is not), and the active underline's `-bottom-px` reaches 1px
          past the trigger to sit over the rail. With the rail on the wrapper that pixel was
          scrollable overflow, and on any platform with classic scrollbars the strip grew a
          vertical scrollbar. `min-w-full` keeps the rail spanning the wrapper when the tabs are
          narrower than it. */}
      <div className="w-full overflow-x-auto" data-testid="run-detail-tabs-scroll">
        <TabsList variant="underline" className="w-max min-w-full">
          <TabsTrigger value="overview">Overview</TabsTrigger>
          <TabsTrigger value="data">Data</TabsTrigger>
          <TabsTrigger value="analysis">Analysis</TabsTrigger>
          <TabsTrigger value="assays">
            Assays
            <TabCount value={counts.assays} />
          </TabsTrigger>
          <TabsTrigger value="quality">Quality</TabsTrigger>
          <TabsTrigger value="mappings">
            Mappings
            <TabCount value={counts.mappings} />
          </TabsTrigger>
          <TabsTrigger value="events">
            Events
            <TabCount value={events?.length} />
          </TabsTrigger>
        </TabsList>
      </div>
      {review.monitors}
      <TabsContent value="overview" className="mt-4 min-w-0">
        <OverviewTab run={run} />
      </TabsContent>
      <TabsContent value="data" className="mt-4 min-w-0 space-y-4">
        {pointCell && (
          <FlaggedPointsPanel runId={run.id} dataRevision={run.data_revision} cell={pointCell} />
        )}
        <DataTab
          draft={run.status === 'draft'}
          runId={run.id}
          dataRevision={run.data_revision}
          hasGasSource={run.has_gas_source}
          runName={run.name}
          catalogFingerprint={run.catalog_fingerprint}
          serverRelease={run.server_release}
          onDataRevisionObserved={onRunDataChanged}
        />
      </TabsContent>
      <TabsContent value="analysis" className="mt-4 min-w-0">
        <AnalysisTab
          canEdit={run.status !== 'archived' && permitsWorkspaceWrite(workspaceRole, 'scientist')}
          key={run.id}
          runId={run.id}
          dataRevision={run.data_revision}
          catalogFingerprint={run.catalog_fingerprint}
        />
      </TabsContent>
      <TabsContent value="assays" className="mt-4 min-w-0">
        <AssaysTab
          key={run.id}
          runId={run.id}
          dataRevision={run.data_revision}
          onAssaysChanged={onRunDataChanged}
        />
      </TabsContent>
      <TabsContent value="quality" className="mt-4 min-w-0 space-y-6">
        <FlaggedPointsPanel key={run.id} runId={run.id} dataRevision={run.data_revision} />
        <CurationPanel runId={run.id} onRunDataChanged={onRunDataChanged} />
      </TabsContent>
      <TabsContent value="mappings" className="mt-4 min-w-0 space-y-6">
        <DataSourcesPanel key={run.id} runId={run.id} onRunDataChanged={onRunDataChanged} />
        <MappingReviewPanel key={run.data_revision} runId={run.id} review={review} />
      </TabsContent>
      <TabsContent value="events" className="mt-4 min-w-0">
        <EventsTab
          key={run.id}
          runId={run.id}
          dataRevision={run.data_revision}
          canEdit={permitsWorkspaceWrite(workspaceRole, 'scientist')}
        />
      </TabsContent>
    </Tabs>
  );
}
