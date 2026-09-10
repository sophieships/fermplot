import { CapabilityGate } from '@/components/capability-gate';
import BoardsView from '@/features/boards/boards-view';

export default function BoardsPage() {
  return (
    <CapabilityGate capability="artifacts">
      <BoardsView />
    </CapabilityGate>
  );
}
