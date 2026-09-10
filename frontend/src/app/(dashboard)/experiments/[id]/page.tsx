import ExperimentDetailView from '@/features/experiments/experiment-detail-view';

export default async function ExperimentDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  return <ExperimentDetailView experimentId={id} />;
}
