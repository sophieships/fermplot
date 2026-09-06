import ArtifactDetailView from '@/features/artifacts/artifact-detail-view';

export default async function ArtifactDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  return <ArtifactDetailView artifactId={id} />;
}
