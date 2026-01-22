'use client';

import { IconFlask2 } from '@tabler/icons-react';
import { ComingSoon } from '@/components/coming-soon';

export default function EquipmentView() {
  return (
    <ComingSoon
      title="Equipment Management"
      description="Monitor and manage your bioprocess equipment, track maintenance schedules, and view equipment utilization."
      icon={IconFlask2}
      relatedLink={{
        label: 'View Runs',
        href: '/runs',
      }}
    />
  );
}
