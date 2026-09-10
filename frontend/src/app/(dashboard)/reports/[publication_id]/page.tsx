import { CapabilityGate } from '@/components/capability-gate';
import ReportDetailView from '@/features/reports/report-detail-view';

export default async function ReportPage({
  params,
}: {
  params: Promise<{ publication_id: string }>;
}) {
  const { publication_id } = await params;
  return (
    <CapabilityGate capability="reports">
      <ReportDetailView publicationId={publication_id} />
    </CapabilityGate>
  );
}
