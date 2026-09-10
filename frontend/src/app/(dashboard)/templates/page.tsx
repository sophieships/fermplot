import { CapabilityGate } from '@/components/capability-gate';
import TemplatesView from '@/features/boards/templates-view';

export default function TemplatesPage() {
  return (
    <CapabilityGate capability="artifacts">
      <TemplatesView />
    </CapabilityGate>
  );
}
