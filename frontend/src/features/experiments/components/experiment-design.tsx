import type { LinkOptions } from '@tanstack/react-router';
import { useState } from 'react';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import type { PlannedUnit } from '@/lib/api/endpoints/experiment-design';
import type { Experiment } from '@/lib/api/endpoints/experiments';
import { dynamic } from '@/lib/dynamic';
import { isExperimentEditable } from '@/lib/validation/experiments.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { designReadOnlyReason } from '../lib/design-utils';
import { uploadDestinationLink } from '../lib/experiment-utils';
import { DesignAnalysisPlanPanel } from './design-analysis-plan-panel';
import { DesignConditionsPanel } from './design-conditions-panel';
import { DesignFactorsPanel } from './design-factors-panel';
import { DesignUnitsPanel } from './design-units-panel';

const Planner = dynamic(() => import('./design-planner-panel'), {
  loading: () => <p role="status">Loading planner…</p>,
});

function DesignTabs({
  experiment,
  active,
  onAssignRuns,
  readOnlyReason,
  canPreview,
  uploadLink,
}: {
  experiment: Experiment;
  active: boolean;
  onAssignRuns?: () => void;
  readOnlyReason: string | null;
  canPreview: boolean;
  uploadLink?: (unit: PlannedUnit) => LinkOptions;
}) {
  const [tab, setTab] = useState('factors');
  const [opened, setOpened] = useState(false);
  const selected = tab === 'planner' && !canPreview ? 'factors' : tab;
  return (
    <Tabs
      value={selected}
      onValueChange={(value) => {
        if (value === 'planner') setOpened(true);
        setTab(value);
      }}
      className="min-w-0 gap-4"
    >
      <TabsList aria-label="Design sections" className="h-auto max-w-full flex-wrap">
        <TabsTrigger value="factors">Factors</TabsTrigger>
        {canPreview && <TabsTrigger value="planner">Planner</TabsTrigger>}
        <TabsTrigger value="units">Units</TabsTrigger>
        <TabsTrigger value="conditions">Conditions</TabsTrigger>
      </TabsList>
      <TabsContent value="factors" forceMount hidden={selected !== 'factors'} className="min-w-0">
        <DesignFactorsPanel
          experimentId={experiment.id}
          active={active && selected === 'factors'}
          readOnlyReason={readOnlyReason}
        />
      </TabsContent>
      {canPreview && (
        <TabsContent value="planner" forceMount hidden={tab !== 'planner'} className="min-w-0">
          {opened && <Planner experiment={experiment} active={active && tab === 'planner'} />}
        </TabsContent>
      )}
      <TabsContent value="units" forceMount hidden={tab !== 'units'} className="min-w-0">
        <DesignUnitsPanel
          experimentId={experiment.id}
          active={active && tab === 'units'}
          readOnlyReason={readOnlyReason}
          onAssignRuns={onAssignRuns}
          uploadLink={uploadLink}
        />
      </TabsContent>
      <TabsContent value="conditions" forceMount hidden={tab !== 'conditions'} className="min-w-0">
        <DesignConditionsPanel
          experimentId={experiment.id}
          active={active && tab === 'conditions'}
          readOnlyReason={readOnlyReason}
        />
      </TabsContent>
    </Tabs>
  );
}
export function ExperimentDesign({
  experiment,
  active,
  onAssignRuns,
}: {
  experiment: Experiment;
  active: boolean;
  onAssignRuns: () => void;
}) {
  const { scopeKey, principal } = useCurrentUser();
  const capabilities = useSessionCapabilities();
  const canEdit = capabilities.can('experiments.design.write');
  const canBind = capabilities.can('experiments.bind');
  const canUpload =
    isExperimentEditable(experiment) && capabilities.can('experiments.upload_destination');
  const readOnlyReason =
    designReadOnlyReason(experiment, principal?.active_workspace?.role) ??
    (canEdit ? null : capabilities.writeUnavailableReason);
  return (
    <section aria-label="Experiment design" className="min-w-0 space-y-4">
      <h2 className="text-base font-medium">Experiment design</h2>
      <DesignTabs
        canPreview={
          capabilities.can('experiments.read') &&
          ((experiment.status === 'planned' &&
            (!experiment.run_count || experiment.planned_unit_count > 0)) ||
            (experiment.status === 'active' && experiment.planned_unit_count > 0))
        }
        key={`${scopeKey}:${principal?.active_workspace?.role}:${experiment.id}:${capabilities.retains('experiments.design.write')}:${capabilities.retains('experiments.bind')}`}
        readOnlyReason={readOnlyReason}
        experiment={experiment}
        active={active}
        onAssignRuns={canBind ? onAssignRuns : undefined}
        uploadLink={canUpload ? (unit) => uploadDestinationLink(experiment.id, unit.id) : undefined}
      />
      <DesignAnalysisPlanPanel
        key={`${scopeKey}:${experiment.id}`}
        experimentId={experiment.id}
        active={active}
        readOnlyReason={readOnlyReason}
      />
    </section>
  );
}
