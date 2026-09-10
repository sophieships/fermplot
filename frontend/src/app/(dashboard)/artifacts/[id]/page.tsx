import { CapabilityGate } from '@/components/capability-gate';
import ArtifactDetailView from '@/features/artifacts/artifact-detail-view';

export default async function ArtifactDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  return (
    <CapabilityGate capability="artifacts">
      <ArtifactDetailView artifactId={id} />
    </CapabilityGate>
  );
}
