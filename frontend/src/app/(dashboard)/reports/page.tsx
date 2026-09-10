import { CapabilityGate } from '@/components/capability-gate';
import ReportsView from '@/features/reports/reports-view';

export default function ReportsPage() {
  return (
    <CapabilityGate capability="reports">
      <ReportsView />
    </CapabilityGate>
  );
}
