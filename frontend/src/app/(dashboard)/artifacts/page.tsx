import { CapabilityGate } from '@/components/capability-gate';
import ArtifactsView from '@/features/artifacts/artifacts-view';

export default function ArtifactsPage() {
  return (
    <CapabilityGate capability="artifacts">
      <ArtifactsView />
    </CapabilityGate>
  );
}
