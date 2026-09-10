'use client';

import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import { useState } from 'react';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { experimentAcceptsUploads } from '@/features/upload/lib/upload-destination';
import type { PlannedUnit } from '@/lib/validation/experiment-design.schema';
import type { Experiment } from '@/lib/validation/experiments.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { designReadOnlyReason } from '../lib/design-utils';
import { uploadDestinationHref } from '../lib/experiment-utils';
import { DesignFactorsPanel } from './design-factors-panel';
import { DesignUnitsPanel } from './design-units-panel';
import { DesignConditionsPanel } from './design-conditions-panel';

function DesignContent({
  experiment,
  active,
  onAssignRuns,
  capabilityReason,
  uploadHref,
}: {
  experiment: Experiment;
  active: boolean;
  onAssignRuns?: () => void;
  capabilityReason: string | null;
  uploadHref?: (unit: PlannedUnit) => string;
}) {
  const { principal } = useCurrentUser();
  const [tab, setTab] = useState('factors');
  const readOnlyReason =
    designReadOnlyReason(experiment.status, principal?.active_workspace?.role) ?? capabilityReason;
  return (
    <section aria-label="Study design" className="min-w-0 space-y-4">
      <div>
        <h2 className="text-base font-medium">Study design</h2>
        <p className="text-muted-foreground mt-1 text-sm">
          Define factors and planned units, then record their conditions. Saved changes appear in
          Activity.
        </p>
      </div>
      <Tabs value={tab} onValueChange={setTab} className="min-w-0 gap-4">
        <TabsList aria-label="Design sections" className="max-w-full">
          <TabsTrigger value="factors">Factors</TabsTrigger>
          <TabsTrigger value="units">Units</TabsTrigger>
          <TabsTrigger value="conditions">Conditions</TabsTrigger>
        </TabsList>
        <TabsContent value="factors" forceMount hidden={tab !== 'factors'} className="min-w-0">
          <DesignFactorsPanel
            experimentId={experiment.id}
            active={active && tab === 'factors'}
            readOnlyReason={readOnlyReason}
          />
        </TabsContent>
        <TabsContent value="units" forceMount hidden={tab !== 'units'} className="min-w-0">
          <DesignUnitsPanel
            experimentId={experiment.id}
            active={active && tab === 'units'}
            readOnlyReason={readOnlyReason}
            onAssignRuns={onAssignRuns}
            uploadHref={uploadHref}
          />
        </TabsContent>
        <TabsContent
          value="conditions"
          forceMount
          hidden={tab !== 'conditions'}
          className="min-w-0"
        >
          <DesignConditionsPanel
            experimentId={experiment.id}
            active={active && tab === 'conditions'}
            readOnlyReason={readOnlyReason}
          />
        </TabsContent>
      </Tabs>
    </section>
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
    experimentAcceptsUploads(experiment.status) &&
    capabilities.can('experiments.upload_destination');
  return (
    <DesignContent
      key={`${scopeKey}:${principal?.active_workspace?.role}:${experiment.id}:${capabilities.retains('experiments.design.write')}:${capabilities.retains('experiments.bind')}`}
      capabilityReason={canEdit ? null : capabilities.writeUnavailableReason}
      experiment={experiment}
      active={active}
      onAssignRuns={canBind ? onAssignRuns : undefined}
      uploadHref={canUpload ? (unit) => uploadDestinationHref(experiment.id, unit.id) : undefined}
    />
  );
}
