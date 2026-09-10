import { CapabilityGate } from '@/components/capability-gate';
import AgentCredentialsView from '@/features/settings/agent-credentials-view';

export default function AgentCredentialsPage() {
  return (
    <CapabilityGate capability="agent_access">
      <AgentCredentialsView />
    </CapabilityGate>
  );
}
